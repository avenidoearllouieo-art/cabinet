#include <Arduino.h>
#include <esp_system.h>
#include <driver/gpio.h>
#include "relay_config.h"
#include "serial_adapter.h"
using namespace taptrack;
// External hardware must establish a safe OFF state during boot/reset and
// enforce independent cutoff and non-overlap. GPIO software cannot prove it.
class RelayDriver final : public Driver {
    bool healthy=false, initialized=false, active=false;
    uint32_t stopped_at=0;
    static constexpr gpio_num_t one=GPIO_NUM_6, two=GPIO_NUM_7;
    static constexpr unsigned off=TAPTRACK_RELAY_ACTIVE_LEVEL==0?1:0;
    bool writeOff(){
        const auto a=gpio_set_level(one,off);
        const auto b=gpio_set_level(two,off);
        return a==ESP_OK && b==ESP_OK;
    }
public:
    void begin(){
#if TAPTRACK_VERIFIED_RELAY_CONFIGURATION
        if (!writeOff()) return;
        gpio_config_t cfg{};
        cfg.pin_bit_mask=(1ULL<<6)|(1ULL<<7);
        cfg.mode=GPIO_MODE_OUTPUT;
        cfg.pull_up_en=GPIO_PULLUP_DISABLE;
        cfg.pull_down_en=GPIO_PULLDOWN_DISABLE;
        cfg.intr_type=GPIO_INTR_DISABLE;
        initialized=gpio_config(&cfg)==ESP_OK;
        healthy=initialized && writeOff();
        stopped_at=millis();
#else
        pinMode(6,INPUT);pinMode(7,INPUT);
#endif
    }
    bool ready() const override {return healthy;}
    bool start(Direction d) override {
        if(!healthy || active || d==Direction::stopped ||
           uint32_t(millis()-stopped_at)<TAPTRACK_REVERSAL_DEADTIME_MS) return false;
        if(!writeOff()){healthy=false;return false;}
        bool first=(d==Direction::opening)==(TAPTRACK_OPEN_CHANNEL==1);
        if(gpio_set_level(first?one:two,1-off)!=ESP_OK){healthy=false;writeOff();return false;}
        active=true;return true;
    }
    void stop() override {
        if(!initialized) return;
        if(!writeOff())healthy=false;
        if(active)stopped_at=millis();
        active=false;
    }
};
char sessionId[17];
SerialAdapter* adapter=nullptr;
Inputs readInputs(){return {digitalRead(17)==HIGH,digitalRead(21)==HIGH,digitalRead(12)==HIGH};}
void output(const char* frame){Serial.print(frame);}
void setup(){
    pinMode(17,INPUT_PULLUP);pinMode(21,INPUT_PULLUP);pinMode(12,INPUT_PULLUP);
    static RelayDriver driver;driver.begin();
    static MotionCore core(driver,TAPTRACK_HEARTBEAT_MS,TAPTRACK_TRAVEL_MS,TAPTRACK_VERIFIED_RELAY_CONFIGURATION && driver.ready());
    uint64_t id=(uint64_t(esp_random())<<32)|esp_random();
    snprintf(sessionId,sizeof(sessionId),"%016llx",(unsigned long long)id);
    static SerialAdapter serialAdapter(core,sessionId,output,
        TAPTRACK_VERIFIED_RELAY_CONFIGURATION && driver.ready()?"RELAY_S2_MOTION_V1":"RELAY_S2_REVIEW_V1");
    adapter=&serialAdapter;
    Serial.begin(115200);
}
void loop(){
    adapter->tick(readInputs(),millis());
    for(unsigned i=0;i<64&&Serial.available();++i)adapter->byte(char(Serial.read()),readInputs(),millis());
    delay(1);
}
