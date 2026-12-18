#include <DHT.h>
#include <Wire.h>
#include <Adafruit_MLX90640.h>
#include <WiFi.h>
#include <WiFiClient.h>
#include <ArduinoJson.h>
#include <DFRobotDFPlayerMini.h>
#include "wifi_secrets.h"

// ─── PIN CONFIG (GaKuna node ESP32) ───────────
const int DHT_PIN      = 4;    // DHT22 temperature/humidity data (4.7–10k pull-up to 3.3V)
#define   DHT_TYPE     DHT22
const int LEFT_LED     = 18;   // Green LED #1 (left arrow) — via transistor
const int CROSS_LED    = 23;   // Red LED (stop/cross) — via transistor
const int RIGHT_LED    = 19;   // Green LED #2 (right arrow) — via transistor
const int DF_RX_PIN    = 16;   // DFPlayer TX → ESP32 RX (Serial2)
const int DF_TX_PIN    = 17;   // DFPlayer RX → ESP32 TX (Serial2, 1kΩ series)
const int MLX_SDA_PIN  = 21;   // MLX90640 SDA (I2C)
const int MLX_SCL_PIN  = 22;   // MLX90640 SCL (I2C)
const uint8_t MLX_ADDR = 0x33; // MLX90640 default I2C address

// ─── AUDIO TRACK MAPPING ─────────────────────
// Copy to the SD card root in this order. play() selects by track index.
// 0001.mp3 = "Go left."
// 0002.mp3 = "Go right."
// 0003.mp3 = "Do not proceed here."
// 0004.mp3 = "Go down."
// 0005.mp3 = "Go up."
// 0006.mp3 = "Go to the other side."
#define TRACK_LEFT   1
#define TRACK_RIGHT  2
#define TRACK_STOP   3
#define TRACK_DOWN   4
#define TRACK_UP     5
#define TRACK_OTHER_SIDE 6

// ─── NETWORK CONFIG ───────────────────────────
const char* SSID        = GAKUNA_WIFI_SSID;
const char* PASSWORD    = GAKUNA_WIFI_PASSWORD;
const char* PI_IP       = "192.168.7.54";
const int   PI_PORT     = 5001;   // Must match ESP32_SERVER_PORT in server.py
const char* NODE_ID     = "node_21"; // Set to this board's ID in the server node registry before flashing
const char* FIRMWARE_VERSION = "1.5.0-test";

// ─── OBJECTS ──────────────────────────────────
DHT dht(DHT_PIN, DHT_TYPE);
Adafruit_MLX90640 mlx;
float mlxFrame[32 * 24];          // 32x24 thermal frame (°C)
bool  mlxReady = false;
DFRobotDFPlayerMini dfPlayer;
WiFiClient client;

// ─── STATE TRACKING ───────────────────────────
String lastCommand   = "";       // Avoid replaying audio on every loop
unsigned long lastSend = 0;      // Throttle sensor sends
const int SEND_INTERVAL = 1000;
const unsigned long CONTROL_TIMEOUT_MS = 5000;
SemaphoreHandle_t controlMutex;
bool systemOn = false;  // Stay dark until the Pi confirms the main switch.
bool controlArmed = false;
bool audioReady = false;
unsigned long lastHeartbeat = 0;
String reportedSign = "OFF";
uint32_t signAck = 0;
uint32_t soundAck = 0;
const unsigned long ARROW_HALF_PERIOD_MS = 500;  // 500 ms on, 500 ms off
int blinkingPin = -1;
unsigned long arrowStartedAt = 0;
bool arrowLit = false;

// ─── HELPERS ──────────────────────────────────
void setLEDs(const String& command) {
    const int pin = command == "LEFT" ? LEFT_LED : command == "RIGHT" ? RIGHT_LED : -1;
    if (pin >= 0 && pin == blinkingPin) return;  // Preserve phase on repeated commands
    blinkingPin = pin;
    digitalWrite(LEFT_LED,  LOW);
    digitalWrite(CROSS_LED, LOW);
    digitalWrite(RIGHT_LED, LOW);

    if (pin >= 0) {
        arrowStartedAt = millis();
        arrowLit = true;
        digitalWrite(pin, HIGH);
    } else if (command == "STOP" || command == "CROSS") digitalWrite(CROSS_LED, HIGH);
    // "OFF" = all stay LOW
}

// Called under controlMutex, independently of sensor reads and network I/O.
void updateArrowBlink(unsigned long now) {
    if (blinkingPin < 0) return;
    const bool lit = ((now - arrowStartedAt) / ARROW_HALF_PERIOD_MS) % 2 == 0;
    if (lit != arrowLit) {
        arrowLit = lit;
        digitalWrite(blinkingPin, lit ? HIGH : LOW);
    }
}

void playAudio(String command) {
    // Only play if command actually changed
    if (command == lastCommand && command != "OFF") return;
    lastCommand = command;

    if (!audioReady) return;
    if      (command == "LEFT")  dfPlayer.play(TRACK_LEFT);
    else if (command == "RIGHT") dfPlayer.play(TRACK_RIGHT);
    else if (command == "STOP")  dfPlayer.play(TRACK_STOP);
    else if (command == "CROSS") dfPlayer.play(TRACK_DOWN);
    else if (command == "OFF")   dfPlayer.stop();
}

// Only an explicit standby request or power transition clears a fault STOP.
void disarmLocked(bool standby) {
    if (controlArmed) lastCommand = "";
    controlArmed = false;
    signAck = soundAck = 0;
    reportedSign = (systemOn && !standby) ? "STOP" : "OFF";
    setLEDs(reportedSign);
    playAudio(reportedSign);
}

void stopTest() {
    xSemaphoreTake(controlMutex, portMAX_DELAY);
    if (controlArmed) disarmLocked(false);
    xSemaphoreGive(controlMutex);
}

void controlWatchdog(void*) {
    for (;;) {
        xSemaphoreTake(controlMutex, portMAX_DELAY);
        const unsigned long now = millis();
        if (controlArmed && now - lastHeartbeat >= CONTROL_TIMEOUT_MS) {
            disarmLocked(false);
        } else if (controlArmed) {
            updateArrowBlink(now);
        }
        xSemaphoreGive(controlMutex);
        vTaskDelay(pdMS_TO_TICKS(20));
    }
}

void handleControlCommand(const String& command) {
    xSemaphoreTake(controlMutex, portMAX_DELAY);
    if (command == "SYSTEM_OFF" || command == "SYSTEM_ON") {
        const bool requested = command == "SYSTEM_ON";
        if (requested != systemOn) {
            systemOn = requested;
            disarmLocked(true);
        }
        xSemaphoreGive(controlMutex);
        return;
    }
    if (!systemOn) {
        xSemaphoreGive(controlMutex);
        return;
    }
    if (controlArmed && millis() - lastHeartbeat >= CONTROL_TIMEOUT_MS) disarmLocked(false);
    if (command == "ARM_TEST") {
        disarmLocked(false);
        lastHeartbeat = millis();
        controlArmed = true;
    } else if (command == "HEARTBEAT") {
        if (controlArmed) lastHeartbeat = millis();
    } else if (command == "DISARM_TEST") {
        disarmLocked(false);
    } else if (command == "STANDBY") {
        disarmLocked(true);
    } else if (controlArmed && (command.startsWith("SET:") || command.startsWith("PLAY:"))) {
        bool sound = command.startsWith("PLAY:");
        int start = sound ? 5 : 4;
        int separator = command.indexOf(':', start);
        if (separator > start) {
            String token = command.substring(start, separator);
            long seq = token.toInt();
            String value = command.substring(separator + 1);
            if (seq > 0 && token == String(seq)) {
                if (sound && audioReady && seq > soundAck) {
                    int track = value.toInt();
                    if (track >= TRACK_LEFT && track <= TRACK_OTHER_SIDE && value == String(track)) {
                        dfPlayer.play(track);
                        soundAck = seq;
                    }
                } else if (!sound && seq > signAck &&
                           (value == "LEFT" || value == "RIGHT" || value == "STOP" ||
                            value == "OFF" || (value == "CROSS" && audioReady))) {
                    setLEDs(value);
                    playAudio(value);
                    reportedSign = value;
                    signAck = seq;
                }
            }
        }
    } else {
        Serial.println("Command rejected: test not armed or invalid.");
    }
    xSemaphoreGive(controlMutex);
}

float readThermalMax() {
    // Returns hottest valid pixel temperature (°C), or NAN on failure
    if (!mlxReady) return NAN;
    if (mlx.getFrame(mlxFrame) != 0) {
        Serial.println("MLX90640 frame read failed!");
        return NAN;
    }
    float maxT = -1000.0;
    for (int i = 0; i < 32 * 24; i++) {
        float t = mlxFrame[i];
        if (isnan(t) || t < -40.0 || t > 300.0) continue;  // skip bad pixels
        if (t > maxT) maxT = t;
    }
    return (maxT > -1000.0) ? maxT : NAN;
}

void connectToWiFi() {
    WiFi.mode(WIFI_STA);
    WiFi.begin(SSID, PASSWORD);
    Serial.print("Connecting to WiFi");
    while (WiFi.status() != WL_CONNECTED) {
        Serial.print(".");
        delay(200);
    }
    Serial.println("\nWiFi connected — IP: " + WiFi.localIP().toString());
}

void connectToPi() {
    Serial.print("Connecting to Pi...");
    while (!client.connect(PI_IP, PI_PORT)) {
        Serial.print(".");
        delay(1000);
    }
    Serial.println("\nConnected to Pi!");
}

// ─── SETUP ────────────────────────────────────
void setup() {
    Serial.begin(115200);
    pinMode(LEFT_LED, OUTPUT);
    pinMode(RIGHT_LED, OUTPUT);
    pinMode(CROSS_LED, OUTPUT);
    setLEDs("OFF");

    // Temperature sensor
    dht.begin();

    // MLX90640 thermal sensor (I2C)
    Wire.begin(MLX_SDA_PIN, MLX_SCL_PIN);
    Wire.setClock(400000);
    if (!mlx.begin(MLX_ADDR, &Wire)) {
        Serial.println("MLX90640 not found — check wiring!");
    } else {
        mlx.setMode(MLX90640_CHESS);
        mlx.setResolution(MLX90640_ADC_18BIT);
        mlx.setRefreshRate(MLX90640_8_HZ);
        mlxReady = true;
        Serial.println("MLX90640 ready.");
    }

    // LED pins
    controlMutex = xSemaphoreCreateMutex();
    if (controlMutex == nullptr) {
        setLEDs("OFF");
        Serial.println("Control mutex unavailable; test control disabled.");
        while (true) delay(1000);
    }
    setLEDs("OFF");

    // DFPlayer
    Serial2.begin(9600, SERIAL_8N1, DF_RX_PIN, DF_TX_PIN);
    Serial.println("Initializing DFPlayer...");
    if (!dfPlayer.begin(Serial2)) {
        Serial.println("DFPlayer not found — check wiring and SD card!");
    } else {
        audioReady = true;
        Serial.println("DFPlayer ready.");
        dfPlayer.volume(25);  // 0-30
    }

    stopTest();
    if (xTaskCreate(controlWatchdog, "control-watchdog", 4096, nullptr, 2, nullptr) != pdPASS) {
        Serial.println("Control watchdog unavailable; test control disabled.");
        while (true) delay(1000);
    }

    // WiFi + Pi connection
    connectToWiFi();
    connectToPi();

    Serial.println("GaKuna Node Ready.");
}

// ─── LOOP ─────────────────────────────────────
void loop() {
    // Reconnect if dropped
    if (!client.connected()) {
        stopTest();
        Serial.println("Pi disconnected, reconnecting...");
        client.stop();
        connectToPi();
    }

    // Send sensor data every SEND_INTERVAL ms
    unsigned long now = millis();
    if (now - lastSend >= SEND_INTERVAL) {
        lastSend = now;

        // Read temperature (DHT22)
        float tempC = dht.readTemperature();
        float humidity = dht.readHumidity();
        if (isnan(tempC)) {
            Serial.println("DHT22 read failed!");
            tempC = -127.0;  // Keep payload valid for server.py
        }
        if (isnan(humidity)) {
            Serial.println("DHT22 humidity read failed!");
            humidity = -127.0;
        }

        // Read thermal hotspot (MLX90640)
        float thermalMax = systemOn ? readThermalMax() : NAN;

        // Build JSON — matches what server.py expects
        DynamicJsonDocument doc(16384);
        doc["node_id"] = NODE_ID;
        doc["firmware_version"] = FIRMWARE_VERSION;
        xSemaphoreTake(controlMutex, portMAX_DELAY);
        doc["control_protocol"] = 3;
        doc["standby_capable"] = true;
        doc["system_on"] = systemOn;
        doc["sign_ack"] = signAck;
        doc["sound_ack"] = soundAck;
        doc["audio_ready"] = audioReady;
        doc["control_armed"] = controlArmed;
        doc["control_sign"] = reportedSign;
        xSemaphoreGive(controlMutex);
        doc["temp"]    = tempC;
        doc["humidity"] = humidity;
        doc["thermal"] = isnan(thermalMax) ? -127.0 : thermalMax;
        doc["seismic"] = 0.0;    // Placeholder — add MPU6050 reading here later
        doc["blocked"] = false;  // Placeholder — add HC-SR04 reading here later

        // Full 32x24 frame so the Pi can render a thermal preview
        if (mlxReady && !isnan(thermalMax)) {
            JsonArray tf = doc.createNestedArray("thermal_frame");
            for (int i = 0; i < 32 * 24; i++) {
                float t = mlxFrame[i];
                if (isnan(t) || t < -40.0 || t > 300.0) tf.add(-127);
                else                                     tf.add((int)roundf(t));
            }
        }

        String payload;
        serializeJson(doc, payload);
        payload += "\n";

        client.print(payload);
        Serial.println("Sent: " + payload);
    }

    // Check for command from Pi
    while (client.available()) {
        String command = client.readStringUntil('\n');
        command.trim();
        command.toUpperCase();

        if (command.length() > 0) {
            Serial.println("Command: " + command);
            handleControlCommand(command);
        }
    }
}
