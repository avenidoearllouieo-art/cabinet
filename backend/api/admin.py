import secrets
import re

from django.conf import settings
from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin
from django.contrib.auth.forms import UserChangeForm, UserCreationForm
from django import forms
from django.core.exceptions import ValidationError
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction
from django.http import Http404, HttpResponseBadRequest, HttpResponseRedirect
from django.shortcuts import render
from django.urls import path, reverse
from django.http import FileResponse, Http404
from django.utils.html import format_html
from django.utils.cache import patch_cache_control

from .models import (
    Section,
    User,
    StudentProfile,
    InstructorProfile,
    AdminProfile,
    Activity,
    ActivityAttachment,
    Submission,
    SubmissionAttachment,
    AccessLog,
    AccessLogPhoto,
    CabinetSession,
    CabinetEvent,
    NFCEnrollmentSession,
    PasswordResetRequest,
    PasswordRecoveryAuditEvent,
    CabinetLocation,
)
from .cabinet_reconciliation import is_recovery_event, RECOVERY_ACTION
from .cabinet_session_maintenance import (
    CONFIRMATION_PHRASE,
    SessionMaintenanceError,
    get_open_sessions,
    parse_session_ids,
    reset_open_sessions,
)
from .student_import import (
    build_instructor,
    build_student,
    read_instructor_workbook,
    read_student_workbook,
    validate_instructor_rows,
    validate_student_rows,
)


class CustomUserChangeForm(UserChangeForm):
    class Meta:
        model = User
        fields = (
            'username', 'email', 'student_id', 'instructor_id', 'administrator_id', 'first_name', 'last_name',
            'section', 'assigned_sections', 'profile_image',
            'is_active', 'is_staff', 'is_superuser', 'role'
        )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field_name in ('student_id', 'instructor_id', 'administrator_id'):
            if field_name in self.fields:
                self.fields[field_name].strip = False
                self.fields[field_name].widget.attrs.update({'inputmode': 'numeric', 'pattern': '[0-9]*'})


@admin.register(User)
class CustomUserAdmin(BaseUserAdmin):
    form = CustomUserChangeForm
    add_form = UserCreationForm
    autocomplete_fields = ('section', 'assigned_sections')
    list_display = ('username', 'email', 'first_name', 'last_name', 'role', 'is_staff', 'is_superuser')
    list_filter = ('role', 'is_staff', 'is_superuser', 'is_active')
    search_fields = ('username', 'email', 'student_id', 'instructor_id', 'administrator_id', 'first_name', 'last_name')
    ordering = ('username',)
    fieldsets = (
        (None, {'fields': ('username', 'password')}),
        ('Personal info', {'fields': ('first_name', 'last_name', 'email', 'section', 'student_id', 'instructor_id', 'administrator_id', 'assigned_sections', 'profile_image')}),
        ('Permissions', {'fields': ('role', 'is_active', 'is_staff', 'is_superuser', 'groups', 'user_permissions')}),
        ('Important dates', {'fields': ('last_login', 'date_joined')}),
    )
    add_fieldsets = (
        (None, {
            'classes': ('wide',),
            'fields': ('username', 'email', 'password1', 'password2', 'role', 'is_active', 'is_staff', 'is_superuser'),
        }),
    )


@admin.register(Section)
class SectionAdmin(admin.ModelAdmin):
    autocomplete_fields = ('instructor',)
    list_display = ('section_id', 'subject_code', 'section_name', 'program', 'year_level', 'instructor', 'status')
    list_filter = ('program', 'year_level', 'status')
    search_fields = ('subject_code', 'section_name', 'program', 'year_level', 'instructor__username', 'instructor__first_name', 'instructor__last_name')
    ordering = ('section_name',)

    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        if db_field.name == 'instructor':
            kwargs['queryset'] = User.objects.filter(role=User.RoleChoices.INSTRUCTOR)
            field = super().formfield_for_foreignkey(db_field, request, **kwargs)
            if field is not None and hasattr(field.widget, 'attrs'):
                field.widget.attrs.update({'placeholder': 'Choose Instructor...', 'data-placeholder': 'Choose Instructor...'})
            return field
        return super().formfield_for_foreignkey(db_field, request, **kwargs)


# -- Custom add forms for each profile type -------------------------------------------------


class StudentCreationForm(forms.ModelForm):
    password1 = forms.CharField(label='Password (optional for NFC enrollment)', widget=forms.PasswordInput, required=False)
    password2 = forms.CharField(label='Password confirmation', widget=forms.PasswordInput, required=False)
    username = forms.CharField(required=False, label='Username')

    def clean_student_id(self):
        value = self.cleaned_data.get('student_id')
        if value and not re.fullmatch(r'[0-9]+', value):
            raise forms.ValidationError('Student ID must contain numbers only.')
        return value

    class Meta:
        model = StudentProfile
        fields = ('username', 'first_name', 'last_name', 'student_id', 'email', 'section', 'profile_image', 'is_active')

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.instance.role = User.RoleChoices.STUDENT
        self.fields['student_id'].strip = False
        self.fields['student_id'].widget.attrs.update({'inputmode': 'numeric', 'pattern': '[0-9]*'})

    def clean_password2(self):
        p1 = self.cleaned_data.get('password1')
        p2 = self.cleaned_data.get('password2')
        if p1 and not p2:
            raise forms.ValidationError('Confirm the password, or leave both password fields blank for NFC enrollment.')
        if p2 and not p1:
            raise forms.ValidationError('Enter a password, or leave both password fields blank for NFC enrollment.')
        if p1 and p2 and p1 != p2:
            raise forms.ValidationError("Passwords don't match")
        return p2

    def save(self, commit=True):
        user = super().save(commit=False)
        # prefer explicit username from form, fallback to student_id or email
        user.username = self.cleaned_data.get('username') or user.student_id or user.email
        if self.cleaned_data.get('password1'):
            user.set_password(self.cleaned_data['password1'])
        else:
            user.set_unusable_password()
        user.role = User.RoleChoices.STUDENT
        user.is_staff = False
        try:
            user.full_clean()
        except forms.ValidationError:
            raise

        if commit:
            user.save()
            # Ensure the relation fields are saved
            self.save_m2m()
        return user


class StudentWorkbookUploadForm(forms.Form):
    workbook = forms.FileField(label='Student workbook (.xlsx)')

    def clean_workbook(self):
        workbook = self.cleaned_data['workbook']
        if not workbook.name.lower().endswith('.xlsx'):
            raise forms.ValidationError('Upload an Excel .xlsx workbook.')
        if workbook.size > 10 * 1024 * 1024:
            raise forms.ValidationError('The workbook must be 10 MB or smaller.')
        return workbook


class InstructorWorkbookUploadForm(forms.Form):
    workbook = forms.FileField(label='Instructor workbook (.xlsx)')

    def clean_workbook(self):
        workbook = self.cleaned_data['workbook']
        if not workbook.name.lower().endswith('.xlsx'):
            raise forms.ValidationError('Upload an Excel .xlsx workbook.')
        if workbook.size > 10 * 1024 * 1024:
            raise forms.ValidationError('The workbook must be 10 MB or smaller.')
        return workbook


class InstructorCreationForm(forms.ModelForm):
    password1 = forms.CharField(label='Password', widget=forms.PasswordInput)
    password2 = forms.CharField(label='Password confirmation', widget=forms.PasswordInput)

    instructor_id = forms.CharField(required=False, label='Instructor ID')
    username = forms.CharField(required=False, label='Username')

    def clean_instructor_id(self):
        value = self.cleaned_data.get('instructor_id')
        if value and not re.fullmatch(r'[0-9]+', value):
            raise forms.ValidationError('Instructor ID must contain numbers only.')
        return value

    class Meta:
        model = InstructorProfile
        fields = ('username', 'first_name', 'last_name', 'instructor_id', 'email', 'assigned_sections', 'profile_image', 'is_active')

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.instance.role = User.RoleChoices.INSTRUCTOR
        self.fields['instructor_id'].strip = False
        self.fields['instructor_id'].widget.attrs.update({'inputmode': 'numeric', 'pattern': '[0-9]*'})

    def clean_password2(self):
        p1 = self.cleaned_data.get('password1')
        p2 = self.cleaned_data.get('password2')
        if p1 and p2 and p1 != p2:
            raise forms.ValidationError("Passwords don't match")
        return p2

    def save(self, commit=True):
        sections = self.cleaned_data.get('assigned_sections', [])
        user = super().save(commit=False)
        # prefer explicit username from form, then instructor_id, then email
        user.username = self.cleaned_data.get('username') or self.cleaned_data.get('instructor_id') or user.instructor_id or user.email
        # set the instructor_id on the user if provided
        if self.cleaned_data.get('instructor_id'):
            user.instructor_id = self.cleaned_data.get('instructor_id')
        user.set_password(self.cleaned_data['password1'])
        user.role = User.RoleChoices.INSTRUCTOR
        user.is_staff = False
        try:
            user.full_clean()
        except forms.ValidationError:
            raise
        if commit:
            user.save()
            # assign selected sections via the ManyToMany assigned_sections
            if sections:
                user.assigned_sections.set(sections)
                # also update Section.instructor FK for backward compatibility
                Section.objects.filter(instructor=user).exclude(pk__in=[s.pk for s in sections]).update(instructor=None)
                Section.objects.filter(pk__in=[s.pk for s in sections]).update(instructor=user)
            else:
                # clear assignments and unset the FK on sections that pointed to this user
                user.assigned_sections.clear()
                Section.objects.filter(instructor=user).update(instructor=None)
        return user


class AdminCreationForm(forms.ModelForm):
    password1 = forms.CharField(label='Password', widget=forms.PasswordInput)
    password2 = forms.CharField(label='Password confirmation', widget=forms.PasswordInput)
    username = forms.CharField(required=False, label='Username')

    def clean_administrator_id(self):
        value = self.cleaned_data.get('administrator_id')
        if value and not value.strip():
            raise forms.ValidationError('This field is required.', code='required')
        if value and not re.fullmatch(r'[0-9]+', value):
            raise forms.ValidationError('Administrator ID must contain numbers only.')
        return value

    class Meta:
        model = AdminProfile
        fields = (
            'username', 'first_name', 'last_name', 'email', 'administrator_id',
            'profile_image', 'is_active',
        )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.instance.role = User.RoleChoices.ADMIN
        self.fields['administrator_id'].required = True
        self.fields['administrator_id'].strip = False
        self.fields['administrator_id'].widget.attrs.update({'inputmode': 'numeric', 'pattern': '[0-9]*'})

    def clean(self):
        cleaned_data = super().clean()
        if not cleaned_data.get('username') and cleaned_data.get('email'):
            cleaned_data['username'] = cleaned_data['email']
        return cleaned_data

    def clean_password2(self):
        p1 = self.cleaned_data.get('password1')
        p2 = self.cleaned_data.get('password2')
        if p1 and p2 and p1 != p2:
            raise forms.ValidationError("Passwords don't match")
        return p2

    def save(self, commit=True):
        user = super().save(commit=False)
        user.set_password(self.cleaned_data['password1'])
        user.role = User.RoleChoices.ADMIN
        user.is_staff = True
        user.is_superuser = True
        try:
            user.full_clean()
        except forms.ValidationError:
            raise
        if commit:
            user.save()
        return user


@admin.register(StudentProfile)
class StudentProfileAdmin(admin.ModelAdmin):
    change_list_template = 'admin/api/studentprofile/change_list.html'
    form = CustomUserChangeForm
    add_form = StudentCreationForm
    autocomplete_fields = ('section',)
    list_display = ('student_id', 'first_name', 'last_name', 'email', 'section', 'nfc_uid', 'is_active')
    search_fields = ('student_id', 'first_name', 'last_name', 'email')

    def get_urls(self):
        custom_urls = [
            path(
                'import-students/',
                self.admin_site.admin_view(self.import_students_view),
                name='api_studentprofile_import_students',
            ),
        ]
        return custom_urls + super().get_urls()

    def changelist_view(self, request, extra_context=None):
        extra_context = extra_context or {}
        extra_context['student_import_url'] = reverse('admin:api_studentprofile_import_students')
        return super().changelist_view(request, extra_context=extra_context)

    def import_students_view(self, request):
        if not self.has_add_permission(request):
            raise PermissionDenied

        context = {
            **self.admin_site.each_context(request),
            'opts': self.model._meta,
            'title': 'Import Students',
            'form': StudentWorkbookUploadForm(),
            'rows': [],
            'errors': [],
            'confirm_nonce': '',
            'result': None,
            'uploaded': False,
        }
        preview_key = 'api_student_import_preview'

        if request.method == 'POST' and request.POST.get('action') == 'confirm':
            preview = request.session.get(preview_key)
            nonce = request.POST.get('confirm_nonce', '')
            if not preview or not secrets.compare_digest(str(preview.get('nonce', '')), nonce):
                request.session.pop(preview_key, None)
                context['errors'] = [{'row': '-', 'column': 'confirmation', 'message': 'The preview expired or is invalid. Upload the workbook again.'}]
                return render(request, 'admin/api/studentprofile/import_students.html', context, status=400)

            rows = preview.get('rows', [])
            prepared, errors = validate_student_rows(rows)
            if errors:
                request.session.pop(preview_key, None)
                context['rows'] = prepared
                context['errors'] = errors
                return render(request, 'admin/api/studentprofile/import_students.html', context, status=400)

            try:
                with transaction.atomic():
                    for row in prepared:
                        student = build_student(row)
                        student.full_clean()
                        student.save()
            except (ValidationError, IntegrityError) as error:
                request.session.pop(preview_key, None)
                context['rows'] = prepared
                if isinstance(error, ValidationError) and hasattr(error, 'message_dict'):
                    context['errors'] = [
                        {'row': '-', 'column': field, 'message': '; '.join(messages)}
                        for field, messages in error.message_dict.items()
                    ]
                else:
                    context['errors'] = [{'row': '-', 'column': 'database', 'message': 'The import conflicted with existing data. No records were imported.'}]
                return render(request, 'admin/api/studentprofile/import_students.html', context, status=400)

            request.session.pop(preview_key, None)
            context['result'] = {'created': len(prepared), 'updated': 0}
            return render(request, 'admin/api/studentprofile/import_students.html', context)

        if request.method == 'POST':
            context['form'] = StudentWorkbookUploadForm(request.POST, request.FILES)
            if context['form'].is_valid():
                context['uploaded'] = True
                rows, workbook_errors = read_student_workbook(context['form'].cleaned_data['workbook'])
                prepared, row_errors = validate_student_rows(rows) if rows else ([], [])
                context['rows'] = prepared
                context['errors'] = workbook_errors + row_errors
                if not context['errors']:
                    nonce = secrets.token_urlsafe(24)
                    request.session[preview_key] = {'nonce': nonce, 'rows': prepared}
                    context['confirm_nonce'] = nonce
            else:
                context['errors'] = [
                    {'row': '-', 'column': 'file', 'message': message}
                    for messages in context['form'].errors.values()
                    for message in messages
                ]

        return render(request, 'admin/api/studentprofile/import_students.html', context)

    def get_fieldsets(self, request, obj=None):
        if obj:
            return (
                (None, {'fields': ('username', 'student_id', 'first_name', 'last_name', 'email', 'section', 'profile_image', 'is_active')}),
            )
        return super().get_fieldsets(request, obj)

    def get_form(self, request, obj=None, **kwargs):
        if obj is None:
            return self.add_form
        return super().get_form(request, obj, **kwargs)

    def save_model(self, request, obj, form, change):
        obj.role = User.RoleChoices.STUDENT
        obj.is_staff = False
        # Remove instructor-specific data when saving a student profile.
        obj.instructor_id = None
        super().save_model(request, obj, form, change)
        if obj.pk:
            obj.assigned_sections.clear()


@admin.register(InstructorProfile)
class InstructorProfileAdmin(admin.ModelAdmin):
    change_list_template = 'admin/api/instructorprofile/change_list.html'
    form = CustomUserChangeForm
    add_form = InstructorCreationForm
    autocomplete_fields = ('assigned_sections',)
    list_display = ('instructor_id', 'first_name', 'last_name', 'email', 'is_active')
    search_fields = ('instructor_id', 'first_name', 'last_name', 'email')

    def get_urls(self):
        custom_urls = [
            path(
                'import-instructors/',
                self.admin_site.admin_view(self.import_instructors_view),
                name='api_instructorprofile_import_instructors',
            ),
        ]
        return custom_urls + super().get_urls()

    def changelist_view(self, request, extra_context=None):
        extra_context = extra_context or {}
        extra_context['instructor_import_url'] = reverse('admin:api_instructorprofile_import_instructors')
        return super().changelist_view(request, extra_context=extra_context)

    def import_instructors_view(self, request):
        if not self.has_add_permission(request):
            raise PermissionDenied

        context = {
            **self.admin_site.each_context(request),
            'opts': self.model._meta,
            'title': 'Import Instructors',
            'form': InstructorWorkbookUploadForm(),
            'rows': [],
            'errors': [],
            'confirm_nonce': '',
            'result': None,
            'uploaded': False,
        }
        preview_key = 'api_instructor_import_preview'

        if request.method == 'POST' and request.POST.get('action') == 'confirm':
            preview = request.session.get(preview_key)
            nonce = request.POST.get('confirm_nonce', '')
            if not preview or not secrets.compare_digest(str(preview.get('nonce', '')), nonce):
                request.session.pop(preview_key, None)
                context['errors'] = [{'row': '-', 'column': 'confirmation', 'message': 'The preview expired or is invalid. Upload the workbook again.'}]
                return render(request, 'admin/api/instructorprofile/import_instructors.html', context, status=400)

            rows = preview.get('rows', [])
            prepared, errors = validate_instructor_rows(rows)
            if errors:
                request.session.pop(preview_key, None)
                context['rows'] = prepared
                context['errors'] = errors
                return render(request, 'admin/api/instructorprofile/import_instructors.html', context, status=400)

            try:
                with transaction.atomic():
                    for row in prepared:
                        instructor = build_instructor(row)
                        instructor.full_clean()
                        instructor.save()
                        pending_section_ids = getattr(instructor, '_pending_section_ids', [])
                        if pending_section_ids:
                            instructor.assigned_sections.set(Section.objects.filter(pk__in=pending_section_ids).distinct())
                            Section.objects.filter(instructor=instructor).exclude(pk__in=pending_section_ids).update(instructor=None)
                            Section.objects.filter(pk__in=pending_section_ids).update(instructor=instructor)
                        else:
                            instructor.assigned_sections.clear()
                            Section.objects.filter(instructor=instructor).update(instructor=None)
            except (ValidationError, IntegrityError) as error:
                request.session.pop(preview_key, None)
                context['rows'] = prepared
                if isinstance(error, ValidationError) and hasattr(error, 'message_dict'):
                    context['errors'] = [
                        {'row': '-', 'column': field, 'message': '; '.join(messages)}
                        for field, messages in error.message_dict.items()
                    ]
                else:
                    context['errors'] = [{'row': '-', 'column': 'database', 'message': 'The import conflicted with existing data. No records were imported.'}]
                return render(request, 'admin/api/instructorprofile/import_instructors.html', context, status=400)

            request.session.pop(preview_key, None)
            context['result'] = {'created': len(prepared), 'updated': 0}
            return render(request, 'admin/api/instructorprofile/import_instructors.html', context)

        if request.method == 'POST':
            context['form'] = InstructorWorkbookUploadForm(request.POST, request.FILES)
            if context['form'].is_valid():
                context['uploaded'] = True
                rows, workbook_errors = read_instructor_workbook(context['form'].cleaned_data['workbook'])
                prepared, row_errors = validate_instructor_rows(rows) if rows else ([], [])
                context['rows'] = prepared
                context['errors'] = workbook_errors + row_errors
                if not context['errors']:
                    nonce = secrets.token_urlsafe(24)
                    request.session[preview_key] = {'nonce': nonce, 'rows': prepared}
                    context['confirm_nonce'] = nonce
            else:
                context['errors'] = [
                    {'row': '-', 'column': 'file', 'message': message}
                    for field, messages in context['form'].errors.items()
                    for message in messages
                ]
                return render(request, 'admin/api/instructorprofile/import_instructors.html', context, status=400)

        return render(request, 'admin/api/instructorprofile/import_instructors.html', context)

    # restrict displayed fields when editing an existing instructor
    def get_fieldsets(self, request, obj=None):
        if obj:
            return (
                (None, {'fields': ('username', 'instructor_id', 'first_name', 'last_name', 'email', 'assigned_sections', 'profile_image', 'is_active')}),
            )
        return super().get_fieldsets(request, obj)

    def get_form(self, request, obj=None, **kwargs):
        if obj is None:
            return self.add_form
        return super().get_form(request, obj, **kwargs)

    def formfield_for_manytomany(self, db_field, request, **kwargs):
        field = super().formfield_for_manytomany(db_field, request, **kwargs)
        if db_field.name == 'assigned_sections' and field is not None and hasattr(field.widget, 'attrs'):
            field.widget.attrs.update({'placeholder': 'Choose section...', 'data-placeholder': 'Choose section...'})
        return field

    def save_model(self, request, obj, form, change):
        obj.role = User.RoleChoices.INSTRUCTOR
        obj.is_staff = False
        # Remove student-specific data when saving an instructor profile.
        obj.student_id = None
        super().save_model(request, obj, form, change)
        # ensure assigned_sections M2M is synced to Section.instructor FK
        try:
            assigned = list(obj.assigned_sections.all())
            if assigned:
                Section.objects.filter(instructor=obj).exclude(pk__in=[s.pk for s in assigned]).update(instructor=None)
                Section.objects.filter(pk__in=[s.pk for s in assigned]).update(instructor=obj)
            else:
                Section.objects.filter(instructor=obj).update(instructor=None)
        except Exception:
            pass


@admin.register(AdminProfile)
class AdminProfileAdmin(admin.ModelAdmin):
    form = CustomUserChangeForm
    add_form = AdminCreationForm
    list_display = ('username', 'first_name', 'last_name', 'email', 'is_staff', 'is_superuser')
    search_fields = ('username', 'first_name', 'last_name', 'email')

    def has_add_permission(self, request):
        # This form grants superuser privileges on creation.
        return request.user.is_superuser and super().has_add_permission(request)

    def get_fieldsets(self, request, obj=None):
        if obj:
            return (
                (None, {'fields': ('username', 'first_name', 'last_name', 'email', 'administrator_id', 'profile_image', 'is_active', 'is_staff', 'is_superuser')}),
            )
        return super().get_fieldsets(request, obj)

    def get_form(self, request, obj=None, **kwargs):
        if obj is None:
            return self.add_form
        return super().get_form(request, obj, **kwargs)

    def save_model(self, request, obj, form, change):
        obj.role = User.RoleChoices.ADMIN
        obj.is_staff = True
        obj.student_id = None
        obj.instructor_id = None
        super().save_model(request, obj, form, change)
        if obj.pk:
            obj.assigned_sections.clear()


class ActivityAttachmentInline(admin.TabularInline):
    model = ActivityAttachment
    extra = 0
    fields = ('file', 'original_filename', 'file_size', 'content_type', 'uploaded_at')
    readonly_fields = ('original_filename', 'file_size', 'content_type', 'uploaded_at')
    can_delete = True
    show_change_link = True


class SubmissionAttachmentInline(admin.TabularInline):
    model = SubmissionAttachment
    extra = 0
    fields = ('file', 'original_filename', 'file_size', 'content_type', 'uploaded_at')
    readonly_fields = ('original_filename', 'file_size', 'content_type', 'uploaded_at')
    can_delete = True


@admin.register(Activity)
class ActivityAdmin(admin.ModelAdmin):
    inlines = [ActivityAttachmentInline]
    autocomplete_fields = ('assigned_sections', 'assigned_instructor', 'created_by')
    list_display = ('title', 'created_by', 'assigned_instructor', 'due_date', 'created_at')
    list_filter = ('created_by', 'due_date', 'status', 'activity_type')
    search_fields = ('title', 'description', 'instructions', 'assigned_instructor__first_name', 'assigned_instructor__last_name', 'created_by__first_name', 'created_by__last_name')
    ordering = ('-created_at',)
    readonly_fields = ('created_at', 'updated_at')
    date_hierarchy = 'created_at'
    fieldsets = (
        ('Overview', {'fields': ('title', 'description', 'instructions', 'activity_type', 'status')}),
        ('Scheduling', {'fields': ('due_date', 'max_score', 'allow_resubmission')}),
        ('Assignments', {'fields': ('section', 'assigned_sections', 'assigned_instructor', 'cabinet_station', 'created_by')}),
        ('Audit', {'fields': ('created_at', 'updated_at')}),
    )

    def save_model(self, request, obj, form, change):
        if not obj.created_by_id:
            obj.created_by = request.user
        super().save_model(request, obj, form, change)

    def formfield_for_manytomany(self, db_field, request, **kwargs):
        field = super().formfield_for_manytomany(db_field, request, **kwargs)
        if db_field.name == 'assigned_sections' and field is not None and hasattr(field.widget, 'attrs'):
            field.widget.attrs.update({'placeholder': 'Choose section...', 'data-placeholder': 'Choose section...'})
        return field

    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        if db_field.name in {'assigned_instructor', 'created_by'}:
            kwargs['queryset'] = User.objects.filter(role=User.RoleChoices.INSTRUCTOR)
            field = super().formfield_for_foreignkey(db_field, request, **kwargs)
            if field is not None and hasattr(field.widget, 'attrs'):
                label = 'Choose Instructor...' if db_field.name == 'assigned_instructor' else 'Choose creator...'
                field.widget.attrs.update({'placeholder': label, 'data-placeholder': label})
            return field
        return super().formfield_for_foreignkey(db_field, request, **kwargs)


@admin.register(Submission)
class SubmissionAdmin(admin.ModelAdmin):
    inlines = [SubmissionAttachmentInline]
    autocomplete_fields = ('student',)
    list_display = ('activity', 'student', 'submitted_at', 'updated_at')
    list_filter = ('activity', 'student')
    search_fields = ('student__first_name', 'student__last_name', 'activity__title')
    ordering = ('-submitted_at',)
    readonly_fields = ('submitted_at', 'updated_at')
    date_hierarchy = 'submitted_at'

    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        if db_field.name == 'student':
            kwargs['queryset'] = User.objects.filter(role=User.RoleChoices.STUDENT)
            field = super().formfield_for_foreignkey(db_field, request, **kwargs)
            if field is not None and hasattr(field.widget, 'attrs'):
                field.widget.attrs.update({'placeholder': 'Choose student...', 'data-placeholder': 'Choose student...'})
            return field
        return super().formfield_for_foreignkey(db_field, request, **kwargs)


@admin.register(CabinetLocation)
class CabinetLocationAdmin(admin.ModelAdmin):
    list_display = ('cabinet_name', 'building_name', 'location_description', 'is_active', 'updated_at')
    list_filter = ('is_active', 'building_name')
    search_fields = ('cabinet_name', 'institution_name', 'college_name', 'location_description')


@admin.register(CabinetSession)
class CabinetSessionAdmin(admin.ModelAdmin):
    list_display = ('station', 'status', 'opened_by_students', 'closed_by_students', 'opened_at', 'closed_at', 'opened_by_count')
    list_filter = ('status', 'station', 'opened_by__role', 'closed_by__role')
    search_fields = ('station', 'notes', 'opened_by__first_name', 'opened_by__last_name', 'opened_by__student_id', 'closed_by__first_name', 'closed_by__last_name')
    ordering = ('-opened_at',)
    readonly_fields = ('session_uuid', 'motor_dispatch_eligible', 'opened_by', 'closed_by', 'opened_at', 'closed_at', 'created_at', 'updated_at')
    date_hierarchy = 'opened_at'

    def get_urls(self):
        custom_urls = [
            path(
                'maintenance/preview/',
                self.admin_site.admin_view(self.maintenance_preview_view),
                name='api_cabinetsession_maintenance_preview',
            ),
            path(
                'maintenance/reset/',
                self.admin_site.admin_view(self.maintenance_reset_view),
                name='api_cabinetsession_maintenance_reset',
            ),
        ]
        return custom_urls + super().get_urls()

    def _check_maintenance_access(self, request):
        if not settings.TAPTRACK_CABINET_SESSION_MAINTENANCE_ENABLED:
            raise Http404
        user = request.user
        if not (
            user.is_authenticated
            and user.is_active
            and user.is_staff
            and user.is_superuser
            and user.role == User.RoleChoices.ADMIN
        ):
            raise PermissionDenied

    def _render_maintenance_page(self, request, *, error='', reset_ids=None, status=200):
        try:
            sessions = get_open_sessions()
        except SessionMaintenanceError as exc:
            return HttpResponseBadRequest(str(exc))
        open_stations = {session.station for session in sessions}
        context = {
            **self.admin_site.each_context(request),
            'opts': self.model._meta,
            'title': 'Temporary cabinet session maintenance',
            'sessions': sessions,
            'station_status': {
                station: 'OCCUPIED' if station in open_stations else 'AVAILABLE'
                for station in ('Station 1', 'Station 2')
            },
            'confirmation_phrase': CONFIRMATION_PHRASE,
            'error': error,
            'reset_ids': reset_ids or [],
        }
        return render(
            request,
            'admin/api/cabinetsession/maintenance.html',
            context,
            status=status,
        )

    def maintenance_preview_view(self, request):
        self._check_maintenance_access(request)
        return self._render_maintenance_page(request)

    def maintenance_reset_view(self, request):
        self._check_maintenance_access(request)
        if request.method != 'POST':
            return HttpResponseBadRequest('Use POST to reset selected sessions.')

        try:
            selected_ids = parse_session_ids(request.POST.getlist('session_ids'))
            if request.POST.get('confirmation') != CONFIRMATION_PHRASE:
                raise SessionMaintenanceError('The confirmation phrase does not match.')
            reset_ids = reset_open_sessions(selected_ids, request.user)
        except SessionMaintenanceError as exc:
            return self._render_maintenance_page(request, error=str(exc), status=400)

        return self._render_maintenance_page(request, reset_ids=reset_ids)

    @admin.display(description='Opened by')
    def opened_by_students(self, obj):
        return ', '.join(user.get_full_name().strip() for user in obj.opened_by.all())

    @admin.display(description='Closed by')
    def closed_by_students(self, obj):
        return ', '.join(user.get_full_name().strip() for user in obj.closed_by.all())

    @admin.display(description='Opened by count')
    def opened_by_count(self, obj):
        return obj.opened_by.count()


class AccessLogAdminForm(forms.ModelForm):
    class Meta:
        model = AccessLog
        fields = '__all__'

    def clean(self):
        cleaned_data = super().clean()
        if self.instance and self.instance.pk:
            raise ValidationError('Access log records are immutable audit entries and cannot be edited.')
        return cleaned_data

    def save(self, commit=True):
        raise ValidationError('Access log records are created only by the NFC cabinet workflow.')


@admin.register(AccessLog)
class AccessLogAdmin(admin.ModelAdmin):
    list_display = ('user', 'nfc_uid', 'station', 'action', 'status', 'cabinet_session', 'access_time', 'photo_thumbnail', 'photo_capture_status', 'photo_captured_at')
    list_filter = ('status', 'action', 'user__section', 'cabinet_name', 'station', 'cabinet_session__status', 'photo__capture_status')
    search_fields = ('user__first_name', 'user__last_name', 'user__student_id', 'nfc_uid', 'cabinet_name', 'station', 'reason')
    ordering = ('-access_time',)
    form = AccessLogAdminForm
    readonly_fields = (
        'user', 'cabinet_session', 'access_time', 'status', 'action', 'nfc_uid',
        'station', 'cabinet_name', 'reason', 'updated_at', 'photo_thumbnail',
        'photo_capture_status', 'photo_captured_at',
    )
    date_hierarchy = 'access_time'

    def get_urls(self):
        return [
            path('<path:object_id>/photo/', self.admin_site.admin_view(self.photo_file_view), name='api_accesslog_photo'),
        ] + super().get_urls()

    def photo_file_view(self, request, object_id):
        access_log = self.get_object(request, object_id)
        if access_log is None or not self.has_view_permission(request, access_log):
            raise Http404
        try:
            photo = access_log.photo
        except AccessLogPhoto.DoesNotExist:
            raise Http404
        if not photo.image:
            raise Http404
        response = FileResponse(photo.image.open('rb'), content_type='image/jpeg')
        response['Content-Disposition'] = f'inline; filename="access-log-{access_log.pk}.jpg"'
        response['X-Content-Type-Options'] = 'nosniff'
        patch_cache_control(response, private=True, no_store=True)
        return response

    @admin.display(description='Photo')
    def photo_thumbnail(self, obj):
        try:
            if obj.photo.image:
                photo_url = reverse('admin:api_accesslog_photo', args=[obj.pk])
                return format_html('<img src="{}" alt="Access photo" style="max-height: 64px; max-width: 96px;">', photo_url)
        except AccessLogPhoto.DoesNotExist:
            pass
        return 'No photo'

    @admin.display(description='Capture status', ordering='photo__capture_status')
    def photo_capture_status(self, obj):
        try:
            return obj.photo.get_capture_status_display()
        except AccessLogPhoto.DoesNotExist:
            return 'Not captured'

    @admin.display(description='Captured at', ordering='photo__captured_at')
    def photo_captured_at(self, obj):
        try:
            return obj.photo.captured_at
        except AccessLogPhoto.DoesNotExist:
            return None

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def has_view_permission(self, request, obj=None):
        return super().has_view_permission(request, obj)

    def get_model_perms(self, request):
        return {'view': self.has_view_permission(request)}


@admin.register(CabinetEvent)
class CabinetEventAdmin(admin.ModelAdmin):
    list_display = ('event_type', 'user', 'timestamp')
    list_filter = ('event_type', 'user')
    search_fields = ('user__first_name', 'user__last_name', 'event_type')
    ordering = ('-timestamp',)
    readonly_fields = ('timestamp',)
    date_hierarchy = 'timestamp'

    def has_change_permission(self, request, obj=None):
        if obj is not None and is_recovery_event(obj):
            return False
        return super().has_change_permission(request, obj)

    def has_delete_permission(self, request, obj=None):
        if obj is not None and is_recovery_event(obj):
            return False
        return super().has_delete_permission(request, obj)

    def delete_queryset(self, request, queryset):
        if queryset.filter(event_type=CabinetEvent.EventTypeChoices.MAINTENANCE,
                           details__action=RECOVERY_ACTION).exists():
            raise PermissionDenied('Cabinet reconciliation audit records cannot be deleted here.')
        super().delete_queryset(request, queryset)


@admin.register(PasswordResetRequest)
class PasswordResetRequestAdmin(admin.ModelAdmin):
    list_display = (
        'request_id', 'account_display', 'student_identifier', 'status',
        'requested_at', 'nfc_uid_verified', 'verified_at', 'used_at', 'expires_at',
    )
    list_filter = ('status', 'nfc_uid_verified', 'requested_at', 'expires_at')
    search_fields = ('request_id', 'user__username', 'user__student_id', 'user__first_name', 'user__last_name')
    date_hierarchy = 'requested_at'
    ordering = ('-requested_at',)
    fields = (
        'request_id', 'account_display', 'student_identifier', 'status',
        'requested_at', 'expires_at', 'nfc_uid_verified', 'verified_at', 'used_at',
        'reset_authorization_expires_at', 'reset_authorization_used_at', 'reason',
    )
    readonly_fields = (
        'request_id', 'account_display', 'student_identifier', 'status',
        'requested_at', 'expires_at', 'nfc_uid_verified', 'verified_at', 'used_at',
        'reset_authorization_expires_at', 'reset_authorization_used_at', 'reason',
    )
    inlines = ()

    def get_inline_instances(self, request, obj=None):
        if obj is None:
            return []
        return [PasswordRecoveryAuditEventInline(self.model, self.admin_site)]

    @admin.display(description='Request')
    def safe_request_reference(self, obj):
        return f'PRR-{obj.pk:06d}'

    @admin.display(description='Account')
    def account_reference(self, obj):
        if not obj.user:
            return 'Masked request'
        identifier = obj.user.student_id or obj.user.username
        return f'{obj.user.get_full_name().strip() or "User"} / •••{identifier[-4:]}'

    @admin.display(description='Student')
    def account_display(self, obj):
        if not obj.user:
            return 'Masked request'
        return obj.user.get_full_name().strip() or 'Name unavailable'

    @admin.display(description='Student account identifier')
    def student_identifier(self, obj):
        return obj.student_id_snapshot or 'Unavailable'

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def has_view_permission(self, request, obj=None):
        user = request.user
        return bool(
            user.is_authenticated
            and user.is_active
            and user.is_staff
            and user.is_superuser
            and user.role == User.RoleChoices.ADMIN
        )

    def get_model_perms(self, request):
        return {'view': self.has_view_permission(request)}


class PasswordRecoveryAuditEventInline(admin.TabularInline):
    model = PasswordRecoveryAuditEvent
    extra = 0
    can_delete = False
    fields = ('timestamp', 'event_type', 'outcome', 'reason_code', 'actor_type')
    readonly_fields = fields

    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(PasswordRecoveryAuditEvent)
class PasswordRecoveryAuditEventAdmin(admin.ModelAdmin):
    list_display = ('timestamp', 'recovery_request', 'account_reference', 'event_type', 'outcome', 'reason_code', 'actor_type')
    list_filter = ('event_type', 'outcome', 'actor_type', 'timestamp')
    search_fields = ('reason_code', 'correlation_id', 'recovery_request__request_id', 'user__student_id', 'user__username')
    date_hierarchy = 'timestamp'
    ordering = ('-timestamp',)
    readonly_fields = (
        'recovery_request', 'user', 'event_type', 'outcome', 'reason_code',
        'actor_type', 'correlation_id', 'timestamp',
    )

    @admin.display(description='Account')
    def account_reference(self, obj):
        if not obj.user:
            return 'Unknown'
        identifier = obj.user.student_id or obj.user.username
        return f'{obj.user.get_full_name().strip() or "User"} / •••{identifier[-4:]}'

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def has_view_permission(self, request, obj=None):
        user = request.user
        return bool(
            user.is_authenticated
            and user.is_active
            and user.is_staff
            and user.is_superuser
            and user.role == User.RoleChoices.ADMIN
        )

    def get_model_perms(self, request):
        return {'view': self.has_view_permission(request)}


@admin.register(NFCEnrollmentSession)
class NFCEnrollmentSessionAdmin(admin.ModelAdmin):
    list_display = ('nfc_uid', 'station', 'cabinet_name', 'status', 'expires_at', 'created_at', 'completed_at', 'completed_by')
    list_filter = ('status',)
    search_fields = ('nfc_uid', 'completed_by__username', 'completed_by__student_id')
    readonly_fields = ('nfc_uid', 'station', 'cabinet_name', 'token_digest', 'token_hash', 'created_at', 'completed_at', 'completed_by')
    ordering = ('-created_at',)
