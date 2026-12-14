#pragma once
#include "motion_core.h"
#include <cstdio>
#include <cstring>
#include <stdint.h>
namespace taptrack {
// Transport-independent V2 framing. No command can arm the motor.
// This review capability is deliberately NOT accepted by the installed host.
class SerialAdapter {
    MotionCore& core;
    const char* session;
    const char* capability;
    void (*send)(const char*);
    char buffer[96]{};
    unsigned used=0, active_cmd=0;
    uint32_t active_txn=0;
    bool discard=false, greeted=false;
    static bool hex16(const char* s) {
        if (strlen(s)!=16) return false;
        for (unsigned i=0;i<16;i++) if (!((s[i]>='0'&&s[i]<='9')||(s[i]>='a'&&s[i]<='f'))) return false;
        return true;
    }
    static bool number(const char* s,uint32_t& v) {
        if (*s<'1'||*s>'9') return false;
        v=0;
        for (;*s;s++) {
            if (*s<'0'||*s>'9') return false;
            unsigned d=unsigned(*s-'0');
            if (v>(UINT32_MAX-d)/10) return false;
            v=v*10+d;
        }
        return true;
    }
    const char* motion() const {return core.motion()==Direction::stopped?"IDLE":"MOVING";}
    void err(const char* reason) {
        char s[96];snprintf(s,sizeof(s),"ERR,2,%s,%s\n",session,reason);send(s);
    }
    void response(uint32_t txn,unsigned cmd,const char* status,const char* reason=nullptr) {
        char s[96];
        snprintf(s,sizeof(s),"RSP,2,%s,%lu,%s,%u%s%s\n",session,(unsigned long)txn,status,cmd,reason?",":"",reason?reason:"");send(s);
    }
    void terminal(Result r) {
        if (!active_txn||r==Result::no_event) return;
        const char* reason="COMMUNICATION_LOST";
        switch(r) {
            case Result::stop_latched: reason="STOP_LATCHED"; break;
            case Result::limit_open: reason="LIMIT_INPUT_OPEN"; break;
            case Result::timeout: reason="MOTION_TIMEOUT"; break;
            case Result::driver_fault: err("DRIVER_FAULT"); active_txn=0;active_cmd=0;return;
            default: break;
        }
        response(active_txn,active_cmd,"ABORTED",reason);
        active_txn=0;active_cmd=0;
    }
    void process(Inputs in,uint32_t now) {
        char* fields[6]{};unsigned n=1;fields[0]=buffer;
        for(char* p=buffer;*p;p++) if(*p==',') {
            *p='\0';if(n==6){err("BAD_FRAME");return;}fields[n++]=p+1;
        }
        if(n<3||strcmp(fields[1],"2")){err("BAD_FRAME");return;}
        char s[96];
        if(n==3&&!strcmp(fields[0],"HELLO")&&hex16(fields[2])) {
            core.hello();greeted=true;
            if(active_txn) terminal(core.latched_fault());
            snprintf(s,sizeof(s),"READY,2,%s,%s,%lu,%s\n",session,fields[2],(unsigned long)core.transaction(),motion());send(s);return;
        }
        if(!greeted){err("HANDSHAKE_REQUIRED");return;}
        if(n==4&&(!strcmp(fields[0],"ARM")||!strcmp(fields[0],"DISARM"))) {
            if(strcmp(session,fields[2])||!hex16(fields[3])){err("STALE_SESSION");return;}
            if(!strcmp(fields[0],"DISARM")) {
                core.disarm();terminal(core.latched_fault());
                snprintf(s,sizeof(s),"DISARMED,2,%s,%s\n",session,fields[3]);send(s);return;
            }
            if(!core.arm(in,now)){err("ACTUATION_INHIBITED");return;}
            snprintf(s,sizeof(s),"ARMED,2,%s,%s\n",session,fields[3]);send(s);return;
        }
        if(n==3&&!strcmp(fields[0],"STATUS")&&hex16(fields[2])) {
            const Result f=core.latched_fault();
            snprintf(s,sizeof(s),"STATE,2,%s,%s,%lu,%s,%u,%u,%u,%u,%s\n",session,fields[2],(unsigned long)core.transaction(),motion(),unsigned(in.stop_open||f==Result::stop_latched),unsigned(in.upper_open),unsigned(in.lower_open),unsigned(f!=Result::no_event && f!=Result::stop_latched),capability);send(s);return;
        }
        if(n==3&&!strcmp(fields[0],"PING")&&hex16(fields[2])) {
            terminal(core.ping(now));snprintf(s,sizeof(s),"PONG,2,%s,%s\n",session,fields[2]);send(s);return;
        }
        uint32_t txn=0,cmd=0;
        if(n!=5||strcmp(fields[0],"CMD")||!hex16(fields[2])||!number(fields[3],txn)||!number(fields[4],cmd)||cmd>4){err("BAD_FRAME");return;}
        if(strcmp(session,fields[2])){response(txn,cmd,"REJECTED","STALE_SESSION");return;}
        if(active_txn){response(txn,cmd,"REJECTED","BUSY");return;}
        if(txn<=core.transaction()){response(txn,cmd,"REJECTED",txn==core.transaction()?"DUPLICATE_TRANSACTION":"STALE_TRANSACTION");return;}
        Result r=core.command(txn,cmd,in,now);
        switch(r){
            case Result::accepted: active_txn=txn;active_cmd=cmd;response(txn,cmd,"ACCEPTED");response(txn,cmd,"BUSY");break;
            case Result::bad_command: response(txn,cmd,"REJECTED","BAD_COMMAND");break;
            case Result::bad_transaction: response(txn,cmd,"REJECTED","STALE_TRANSACTION");break;
            case Result::stop_latched: response(txn,cmd,"REJECTED","STOP_LATCHED");break;
            case Result::limit_open: response(txn,cmd,"REJECTED","TARGET_LIMIT_ACTIVE");break;
            default: err("ACTUATION_INHIBITED");break;
        }
    }
public:
    SerialAdapter(MotionCore& c,const char* id,void (*output)(const char*),const char* cap="RELAY_S2_REVIEW_V1"):core(c),session(id),capability(cap),send(output){}
    void tick(Inputs in,uint32_t now){terminal(core.update(in,now));}
    void byte(char c,Inputs in,uint32_t now){
        tick(in,now);
        if(c=='\n'){
            if(!discard&&used){buffer[used]=0;process(in,now);}
            else if(discard)err("BAD_FRAME");
            used=0;discard=false;return;
        }
        if(discard)return;
        if(c<32||c>126||used>=95){used=0;discard=true;return;}
        buffer[used++]=c;
    }
};
}
