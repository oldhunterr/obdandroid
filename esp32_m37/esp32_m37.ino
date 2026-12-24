// ============================================================================
// 2012 Infiniti M37 (Y51) — ESP32 OBD-II Bridge, Daily Trip Logger & HA Device
// ============================================================================
// Features on a regular 4MB ESP32 (partition scheme: huge_app — 3MB App / 1MB LittleFS):
//  1. NimBLE Client -> connects automatically to KONNWEI BLE (FFF0/FFF1/FFF2)
//  2. Simultaneous Wi-Fi AP ("M37-DASH" @ 192.168.4.1) + Multi-Wi-Fi 2.4GHz STA
//     - Automatically scans & picks the strongest of up to 3 saved 2.4 GHz networks
//  3. Non-blocking HTTP + SSE server @ 192.168.4.1:
//     - /api/stream (live SSE stream compatible with M37 Head-Unit APK & web dashboard)
//     - /api/state, /api/mode, /api/diag/scan, /api/diag/clear, /api/action
//     - /api/trips (saved daily/trip speed-over-time logs)
//     - /api/sync  (1-tap manual sync to Home Assistant!)
//     - /api/wifi_scan & /api/config (web setup portal — no re-flashing for Wi-Fi/MQTT!)
//  4. Offline 1 Hz Trip & Daily Speed Logger stored in LittleFS (~900 KB = ~10+ hrs)
//  5. Native Home Assistant Device via MQTT Auto-Discovery ("2012 Infiniti M37 (Y51)")
//     - Retained state so entities never go "Unavailable" when away from home
//     - Publishes daily distance, max/avg speed, odometer, battery, coolant, DTCs,
//       driveway Wi-Fi RSSI, and trip speed-over-time series!
// ============================================================================

#include <Arduino.h>
#include <WiFi.h>
#include <Preferences.h>
#include <LittleFS.h>
#include <NimBLEDevice.h>
#include <PubSubClient.h>
#include <time.h>

// ---------------- Default Configuration ----------------
static const char* AP_SSID = "M37-DASH";
static const char* AP_PASS = "infiniti37";
static const char* DEFAULT_OBD_MAC = "7B:B7:10:07:15:04";

// KONNWEI BLE GATT UUIDs
static NimBLEUUID UUID_FFF0("fff0");
static NimBLEUUID UUID_FFF1("fff1");
static NimBLEUUID UUID_FFF2("fff2");

// ---------------- Persistent User Settings (NVS) ----------------
struct AppConfig {
  String obdMac = DEFAULT_OBD_MAC;
  String wifiSsid[3] = { "", "", "" };
  String wifiPass[3] = { "", "", "" };
  String mqttHost = "";
  uint16_t mqttPort = 1883;
  String mqttUser = "";
  String mqttPass = "";
  int tzOffsetSec = 10800; // Default UTC+3; editable in web setup
};
AppConfig cfg;
Preferences prefs;

// ---------------- Shared Live CAN Telemetry State ----------------
struct CanFrame {
  char id[4];
  uint8_t dlc;
  uint8_t data[8];
  uint32_t count;
  uint32_t lastMs;
};
static const int MAX_CAN_IDS = 48;
CanFrame canFrames[MAX_CAN_IDS];
int canFrameCount = 0;

struct Telemetry {
  bool bleConnected = false;
  char status[72] = "Booting ESP32...";
  char adapter[32] = "ELM327";
  char pollMode[12] = "turbo";
  double rpm = 0;
  double speedKmh = 0;
  double speedMph = 0;
  uint32_t odometerKm = 0;
  double voltage = 0;
  char gear[4] = "--";
  double throttlePct = 0;
  int engineLoadRaw = 0;
  bool hasCoolant = false;
  double coolantC = 0;
  bool hasAmbient = false;
  double ambientC = 0;
  double steeringDeg = 0;
  double steeringRate = 0;
  bool brakePedal = false;
  int brakePressure = 0;
  double accelG = 0;
  bool handbrake = false;
  bool engineRunning = false;
  bool acOn = false;
  bool hvacOn = false;
  int hvacBlower = 0;
  int cruiseSetKmh = 0;
  bool tcsOff = false;
  bool oilWarning = false;
  bool keyPresent = false;
  int transRpm = 0;
  double wFL = 0, wFR = 0, wRL = 0, wRR = 0;
  double tpFL = 0, tpFR = 0, tpRL = 0, tpRR = 0;
  bool doorFL = false, doorFR = false, doorRL = false, doorRR = false, trunk = false;
  bool lPark = false, lLow = false, lHigh = false, tLeft = false, tRight = false, acc = false, ign = false;
  uint32_t totalFrames = 0;
  double fps = 0;
  double rpmHz = 0;
  double bodyHz = 0;
  int dtcCount = 0;
  char dtcList[96] = "";
};
Telemetry live;
SemaphoreHandle_t stateMutex;

// ---------------- Trip & Daily Speed Logger ----------------
static const int MAX_TRIP_POINTS = 360; // Downsampled speed-over-time series per trip (1 pt every 5s = 30 min; auto-decimates if longer)
struct TripState {
  bool active = false;
  uint32_t startMillis = 0;
  uint32_t lastSampleMs = 0;
  uint32_t startOdo = 0;
  uint32_t endOdo = 0;
  double distKm = 0;
  double maxSpeed = 0;
  double speedSum = 0;
  uint32_t movingSecs = 0;
  uint32_t totalSecs = 0;
  double maxRpm = 0;
  double maxCoolant = -99;
  double minVolt = 99;
  uint8_t speedPts[MAX_TRIP_POINTS];
  int ptCount = 0;
  int sampleEverySec = 5;
  int secAccum = 0;
  uint16_t maxInBucket = 0;
};
TripState curTrip;

// Daily accumulator (persisted in NVS / reset on date change)
struct DailyStats {
  String dateStr = "today";
  double distKm = 0;
  double maxSpeed = 0;
  double avgSpeed = 0;
  double speedSum = 0;
  uint32_t movingSecs = 0;
  int tripCount = 0;
  uint32_t lastOdo = 0;
  double lastVolt = 0;
  double lastCoolant = 0;
  double lastAmbient = 0;
};
DailyStats daily;

// ---------------- Home Assistant Sync State ----------------
volatile bool manualSyncRequested = false;
bool haSyncInProgress = false;
String lastSyncStatus = "Not synced yet";
String lastSyncTime = "--";
String lastConnectedSsid = "--";
int lastWifiRssi = 0;
uint32_t lastAutoSyncAttemptMs = 0;
int pendingTripFiles = 0;

// ---------------- Diagnostic Job Queue (HTTP -> OBD BLE Task) ----------------
struct DiagReq {
  volatile bool pending = false;
  volatile bool done = false;
  char kind[16] = "";
  char arg1[32] = "";
  String resultJson = "";
};
DiagReq diagReq;

// ---------------- BLE RX Buffer & Client ----------------
static NimBLEClient* bleClient = nullptr;
static NimBLERemoteCharacteristic* bleRxChar = nullptr;
static NimBLERemoteCharacteristic* bleTxChar = nullptr;
static SemaphoreHandle_t bleRxMutex;
static String bleRxBuf;
static volatile bool bleLinkUp = false;
static volatile uint32_t rpmFramesCnt = 0;
static volatile uint32_t bodyFramesCnt = 0;

// ---------------- Networking ----------------
WiFiServer httpServer(80);
static const int MAX_SSE = 3;
WiFiClient sseClients[MAX_SSE];
uint32_t lastSsePushMs = 0;
WiFiClient mqttNet;
PubSubClient mqtt(mqttNet);

// ---------------- Utility Helpers ----------------
static String jsonEsc(const String& s) {
  String out;
  out.reserve(s.length() + 8);
  for (size_t i = 0; i < s.length(); i++) {
    char c = s[i];
    if (c == '"') out += "\\\"";
    else if (c == '\\') out += "\\\\";
    else if (c == '\r' || c == '\n') out += ' ';
    else if ((uint8_t)c >= 32) out += c;
  }
  return out;
}

static String urlDecode(const String& s) {
  String out;
  out.reserve(s.length());
  for (size_t i = 0; i < s.length(); i++) {
    if (s[i] == '+') out += ' ';
    else if (s[i] == '%' && i + 2 < s.length()) {
      char h[3] = { s[i + 1], s[i + 2], 0 };
      out += (char)strtol(h, nullptr, 16);
      i += 2;
    } else out += s[i];
  }
  return out;
}

static String getQueryParam(const String& q, const char* key) {
  String k = String(key) + "=";
  int idx = q.indexOf(k);
  while (idx > 0 && q[idx - 1] != '&') idx = q.indexOf(k, idx + 1);
  if (idx < 0) return "";
  int start = idx + k.length();
  int end = q.indexOf('&', start);
  String val = (end < 0) ? q.substring(start) : q.substring(start, end);
  return urlDecode(val);
}

static void loadConfig() {
  prefs.begin("m37cfg", true);
  cfg.obdMac = prefs.getString("obdMac", DEFAULT_OBD_MAC);
  for (int i = 0; i < 3; i++) {
    cfg.wifiSsid[i] = prefs.getString(("ssid" + String(i)).c_str(), "");
    cfg.wifiPass[i] = prefs.getString(("pass" + String(i)).c_str(), "");
  }
  cfg.mqttHost = prefs.getString("mqHost", "");
  cfg.mqttPort = prefs.getUShort("mqPort", 1883);
  cfg.mqttUser = prefs.getString("mqUser", "");
  cfg.mqttPass = prefs.getString("mqPass", "");
  cfg.tzOffsetSec = prefs.getInt("tzOff", 10800);
  daily.dateStr = prefs.getString("dDate", "today");
  daily.distKm = prefs.getDouble("dDist", 0.0);
  daily.maxSpeed = prefs.getDouble("dMaxSpd", 0.0);
  daily.speedSum = prefs.getDouble("dSpdSum", 0.0);
  daily.movingSecs = prefs.getUInt("dMovSec", 0);
  daily.tripCount = prefs.getInt("dTrips", 0);
  daily.lastOdo = prefs.getUInt("dOdo", 0);
  daily.avgSpeed = daily.movingSecs > 0 ? (daily.speedSum / daily.movingSecs) : 0.0;
  prefs.end();
}

static void saveConfig() {
  prefs.begin("m37cfg", false);
  prefs.putString("obdMac", cfg.obdMac);
  for (int i = 0; i < 3; i++) {
    prefs.putString(("ssid" + String(i)).c_str(), cfg.wifiSsid[i]);
    prefs.putString(("pass" + String(i)).c_str(), cfg.wifiPass[i]);
  }
  prefs.putString("mqHost", cfg.mqttHost);
  prefs.putUShort("mqPort", cfg.mqttPort);
  prefs.putString("mqUser", cfg.mqttUser);
  prefs.putString("mqPass", cfg.mqttPass);
  prefs.putInt("tzOff", cfg.tzOffsetSec);
  prefs.end();
}

static void saveDailyStats() {
  prefs.begin("m37cfg", false);
  prefs.putString("dDate", daily.dateStr);
  prefs.putDouble("dDist", daily.distKm);
  prefs.putDouble("dMaxSpd", daily.maxSpeed);
  prefs.putDouble("dSpdSum", daily.speedSum);
  prefs.putUInt("dMovSec", daily.movingSecs);
  prefs.putInt("dTrips", daily.tripCount);
  prefs.putUInt("dOdo", daily.lastOdo);
  prefs.end();
}

// ---------------- LittleFS Trip Log Management ----------------
static int countPendingTrips() {
  if (!LittleFS.exists("/trips.jsonl")) return 0;
  File f = LittleFS.open("/trips.jsonl", "r");
  if (!f) return 0;
  int cnt = 0;
  while (f.available()) {
    String line = f.readStringUntil('\n');
    if (line.indexOf("\"synced\":false") >= 0) cnt++;
  }
  f.close();
  return cnt;
}

static void appendTripToFlash(const TripState& t) {
  if (t.totalSecs < 15 && t.distKm < 0.05) return; // Ignore brief ignition-only flickers
  // Keep file under ~350 KB by rotating oldest lines if needed
  if (LittleFS.exists("/trips.jsonl")) {
    File fChk = LittleFS.open("/trips.jsonl", "r");
    size_t sz = fChk ? fChk.size() : 0;
    if (fChk) fChk.close();
    if (sz > 350000) {
      LittleFS.remove("/trips_old.jsonl");
      LittleFS.rename("/trips.jsonl", "/trips_old.jsonl");
    }
  }

  double avgSpd = (t.movingSecs > 0) ? (t.speedSum / t.movingSecs) : 0.0;
  uint32_t id = (uint32_t)(millis() / 1000);
  time_t nowEpoch = time(nullptr);

  String js = "{\"id\":" + String(id)
    + ",\"epoch\":" + String((long)nowEpoch)
    + ",\"durSec\":" + String(t.totalSecs)
    + ",\"distKm\":" + String(t.distKm, 2)
    + ",\"maxSpd\":" + String(t.maxSpeed, 1)
    + ",\"avgSpd\":" + String(avgSpd, 1)
    + ",\"maxRpm\":" + String((int)t.maxRpm)
    + ",\"maxCool\":" + String(t.maxCoolant > -50 ? (int)t.maxCoolant : 0)
    + ",\"minVolt\":" + String(t.minVolt < 50 ? t.minVolt : 0.0, 1)
    + ",\"odo\":" + String(t.endOdo > 0 ? t.endOdo : daily.lastOdo)
    + ",\"stepSec\":" + String(t.sampleEverySec)
    + ",\"synced\":false,\"pts\":[";
  for (int i = 0; i < t.ptCount; i++) {
    if (i > 0) js += ',';
    js += String(t.speedPts[i]);
  }
  js += "]}\n";

  File f = LittleFS.open("/trips.jsonl", "a");
  if (f) {
    f.print(js);
    f.close();
  }
  daily.tripCount++;
  saveDailyStats();
  pendingTripFiles = countPendingTrips();
}

static void markAllTripsSynced() {
  if (!LittleFS.exists("/trips.jsonl")) { pendingTripFiles = 0; return; }
  File in = LittleFS.open("/trips.jsonl", "r");
  File out = LittleFS.open("/trips_tmp.jsonl", "w");
  if (in && out) {
    while (in.available()) {
      String line = in.readStringUntil('\n');
      line.trim();
      if (line.length() < 4) continue;
      line.replace("\"synced\":false", "\"synced\":true");
      out.println(line);
    }
  }
  if (in) in.close();
  if (out) out.close();
  LittleFS.remove("/trips.jsonl");
  LittleFS.rename("/trips_tmp.jsonl", "/trips.jsonl");
  pendingTripFiles = 0;
}

// ---------------- Infiniti M37 (Y51) CAN Frame Decoder ----------------
static int hexNib(char c) {
  if (c >= '0' && c <= '9') return c - '0';
  if (c >= 'A' && c <= 'F') return c - 'A' + 10;
  if (c >= 'a' && c <= 'f') return c - 'a' + 10;
  return -1;
}

static void decodeGear(uint8_t b, char out[4]) {
  switch (b) {
    case 0x08: strcpy(out, "P"); break;
    case 0x10: strcpy(out, "R"); break;
    case 0x18: strcpy(out, "N"); break;
    case 0x20: strcpy(out, "D"); break;
    case 0x28: strcpy(out, "DS"); break;
    default: {
      uint8_t low = b & 0x07;
      if (low >= 1 && low <= 7) snprintf(out, 4, "M%u", low);
      else strcpy(out, "--");
      break;
    }
  }
}

static void parseCanLine(const String& rawLine) {
  String s;
  s.reserve(rawLine.length());
  for (size_t i = 0; i < rawLine.length(); i++) {
    char c = rawLine[i];
    if ((c >= '0' && c <= '9') || (c >= 'A' && c <= 'F') || (c >= 'a' && c <= 'f')) {
      s += (char)toupper(c);
    }
  }
  if (s.length() < 5 || s.length() > 19 || ((s.length() - 3) & 1)) return;

  char id[4] = { s[0], s[1], s[2], 0 };
  int dlc = (s.length() - 3) / 2;
  if (dlc < 1 || dlc > 8) return;
  uint8_t d[8] = {0};
  for (int i = 0; i < dlc; i++) {
    int hi = hexNib(s[3 + i * 2]);
    int lo = hexNib(s[4 + i * 2]);
    if (hi < 0 || lo < 0) return;
    d[i] = (uint8_t)((hi << 4) | lo);
  }

  uint32_t now = millis();
  xSemaphoreTake(stateMutex, portMAX_DELAY);

  // Store raw frame
  int idx = -1;
  for (int i = 0; i < canFrameCount; i++) {
    if (strcmp(canFrames[i].id, id) == 0) { idx = i; break; }
  }
  if (idx < 0 && canFrameCount < MAX_CAN_IDS) {
    idx = canFrameCount++;
    strcpy(canFrames[idx].id, id);
    canFrames[idx].count = 0;
  }
  if (idx >= 0) {
    canFrames[idx].dlc = dlc;
    memcpy(canFrames[idx].data, d, dlc);
    canFrames[idx].count++;
    canFrames[idx].lastMs = now;
  }
  live.totalFrames++;

  // Decode Infiniti M37 Y51 signals
  if (strcmp(id, "180") == 0 && dlc >= 6) {
    rpmFramesCnt++;
    live.rpm = ((uint16_t(d[0]) << 8) | d[1]) * 0.125;
    live.engineRunning = (live.rpm > 350.0);
    live.engineLoadRaw = d[2];
    live.throttlePct = (d[5] * 100.0) / 255.0;
    live.acOn = (d[3] & 0x08) != 0;
  } else if (strcmp(id, "354") == 0 && dlc >= 7) {
    live.speedKmh = ((uint16_t(d[0]) << 8) | d[1]) * 0.01;
    live.speedMph = live.speedKmh * 0.621371;
    live.brakePedal = (d[6] & 0x10) != 0 || (live.brakePressure > 2);
    live.tcsOff = (d[4] & 0x20) != 0;
  } else if (strcmp(id, "355") == 0 && dlc >= 4) {
    double cl = ((uint16_t(d[0]) << 8) | d[1]) * 0.01;
    if (live.speedKmh == 0 && cl > 0) { live.speedKmh = cl; live.speedMph = cl * 0.621371; }
  } else if (strcmp(id, "284") == 0 && dlc >= 4) {
    live.wFR = ((uint16_t(d[0]) << 8) | d[1]) * 0.005;
    live.wFL = ((uint16_t(d[2]) << 8) | d[3]) * 0.005;
  } else if (strcmp(id, "285") == 0 && dlc >= 4) {
    live.wRR = ((uint16_t(d[0]) << 8) | d[1]) * 0.005;
    live.wRL = ((uint16_t(d[2]) << 8) | d[3]) * 0.005;
  } else if (strcmp(id, "002") == 0 && dlc >= 3) {
    int16_t rawS = (int16_t)(d[0] | (uint16_t(d[1]) << 8));
    live.steeringDeg = rawS * 0.1;
    live.steeringRate = d[2];
  } else if (strcmp(id, "292") == 0 && dlc >= 7) {
    live.brakePressure = d[6];
    if (live.brakePressure > 2) live.brakePedal = true;
    uint16_t rawG = (uint16_t(d[0]) << 8) | d[1];
    live.accelG = ((rawG * 0.0005 - 16.5) / 9.81);
  } else if (strcmp(id, "5C5") == 0 && dlc >= 4) {
    uint32_t odo = ((uint32_t)d[1] << 16) | ((uint32_t)d[2] << 8) | d[3];
    if (odo > 0 && odo < 2000000) {
      live.odometerKm = odo;
      daily.lastOdo = odo;
    }
    live.handbrake = (d[0] & 0x04) != 0;
  } else if (strcmp(id, "421") == 0 && dlc >= 1) {
    decodeGear(d[0], live.gear);
  } else if (strcmp(id, "60D") == 0 && dlc >= 2) {
    bodyFramesCnt++;
    live.lLow = (d[0] & 0x02) != 0;
    live.lPark = (d[0] & 0x04) != 0;
    live.doorFL = (d[0] & 0x08) != 0;
    live.doorFR = (d[0] & 0x10) != 0;
    live.doorRL = (d[0] & 0x20) != 0;
    live.doorRR = (d[0] & 0x40) != 0;
    live.trunk = (d[0] & 0x80) != 0;
    live.acc = (d[1] & 0x02) != 0;
    live.ign = (d[1] & 0x04) != 0;
    live.lHigh = (d[1] & 0x08) != 0;
    live.tLeft = (d[1] & 0x20) != 0;
    live.tRight = (d[1] & 0x40) != 0;
  } else if (strcmp(id, "625") == 0 && dlc >= 2) {
    if (d[1] & 0x40) live.lPark = true;
    if (d[1] & 0x20) live.lLow = true;
    if (d[1] & 0x10) live.lHigh = true;
  } else if (strcmp(id, "551") == 0 && dlc >= 6) {
    live.coolantC = (double)d[0] - 40.0;
    live.hasCoolant = true;
    daily.lastCoolant = live.coolantC;
    live.cruiseSetKmh = (d[4] == 0xFF) ? 0 : d[4];
  } else if (strcmp(id, "54C") == 0 && dlc >= 7) {
    live.ambientC = d[6] * 0.5 - 40.0;
    live.hasAmbient = true;
    daily.lastAmbient = live.ambientC;
  } else if (strcmp(id, "54B") == 0 && dlc >= 4) {
    live.hvacOn = (d[0] & 0x80) != 0;
    live.hvacBlower = d[3] & 0x0F;
  } else if (strcmp(id, "358") == 0 && dlc >= 4) {
    live.keyPresent = (d[0] & 0x01) != 0;
    live.oilWarning = (d[3] & 0x20) != 0;
  } else if (strcmp(id, "385") == 0 && dlc >= 6) {
    live.tpFL = d[2] * 0.25; live.tpFR = d[3] * 0.25;
    live.tpRL = d[4] * 0.25; live.tpRR = d[5] * 0.25;
  } else if (strcmp(id, "176") == 0 && dlc >= 4) {
    live.transRpm = (uint16_t(d[2]) << 8) | d[3];
  }

  xSemaphoreGive(stateMutex);
}

// ---------------- NimBLE Client Callbacks & ELM327 Helpers ----------------
static void bleNotifyCb(NimBLERemoteCharacteristic* chr, uint8_t* data, size_t len, bool isNotify) {
  if (!data || len == 0) return;
  xSemaphoreTake(bleRxMutex, portMAX_DELAY);
  for (size_t i = 0; i < len; i++) {
    bleRxBuf += (char)data[i];
  }
  if (bleRxBuf.length() > 4096) bleRxBuf.remove(0, bleRxBuf.length() - 2048);
  xSemaphoreGive(bleRxMutex);
}

class M37BleClientCb : public NimBLEClientCallbacks {
  void onDisconnect(NimBLEClient* c, int reason) override {
    bleLinkUp = false;
  }
};
static M37BleClientCb bleClientCb;

static bool bleConnectKonnwei() {
  if (bleClient) {
    if (bleClient->isConnected()) bleClient->disconnect();
    NimBLEDevice::deleteClient(bleClient);
    bleClient = nullptr;
    bleRxChar = nullptr;
    bleTxChar = nullptr;
  }

  xSemaphoreTake(stateMutex, portMAX_DELAY);
  snprintf(live.status, sizeof(live.status), "Scanning BLE %s...", cfg.obdMac.c_str());
  xSemaphoreGive(stateMutex);

  NimBLEScan* scan = NimBLEDevice::getScan();
  scan->setActiveScan(true);
  scan->setInterval(45);
  scan->setWindow(30);
  NimBLEScanResults results = scan->getResults(3500, false);

  NimBLEAddress targetAddr;
  bool found = false;
  String wantMac = cfg.obdMac;
  wantMac.toLowerCase();

  for (int i = 0; i < results.getCount(); i++) {
    const NimBLEAdvertisedDevice* dev = results.getDevice(i);
    String addr = String(dev->getAddress().toString().c_str());
    addr.toLowerCase();
    String name = String(dev->getName().c_str());
    if (addr == wantMac || (wantMac.isEmpty() && (name.indexOf("KONNWEI") >= 0 || name.indexOf("OBD") >= 0))) {
      targetAddr = dev->getAddress();
      found = true;
      break;
    }
  }
  scan->clearResults();

  if (!found) {
    // Fallback: attempt direct connect with public address
    targetAddr = NimBLEAddress(cfg.obdMac.c_str(), BLE_ADDR_PUBLIC);
  }

  xSemaphoreTake(stateMutex, portMAX_DELAY);
  snprintf(live.status, sizeof(live.status), "Connecting KONNWEI BLE...");
  xSemaphoreGive(stateMutex);

  bleClient = NimBLEDevice::createClient();
  bleClient->setClientCallbacks(&bleClientCb, false);
  bleClient->setConnectTimeout(6000);
  if (!bleClient->connect(targetAddr)) {
    NimBLEDevice::deleteClient(bleClient);
    bleClient = nullptr;
    return false;
  }

  // Prefer KONNWEI FFF0 / FFF1 / FFF2
  NimBLERemoteService* svc = bleClient->getService(UUID_FFF0);
  if (svc) {
    bleRxChar = svc->getCharacteristic(UUID_FFF1);
    bleTxChar = svc->getCharacteristic(UUID_FFF2);
  }
  // Fallback: first custom service with Notify + Write
  if (!bleRxChar || !bleTxChar) {
    for (auto* s : bleClient->getServices(true)) {
      String u = String(s->getUUID().toString().c_str());
      u.toLowerCase();
      if (u.indexOf("1800") >= 0 || u.indexOf("1801") >= 0 || u.indexOf("180a") >= 0) continue;
      NimBLERemoteCharacteristic* r = nullptr;
      NimBLERemoteCharacteristic* w = nullptr;
      for (auto* c : s->getCharacteristics(true)) {
        if (c->canNotify() || c->canIndicate()) r = c;
        if (c->canWrite() || c->canWriteNoResponse()) w = c;
      }
      if (r && w) { bleRxChar = r; bleTxChar = w; break; }
    }
  }

  if (!bleRxChar || !bleTxChar) {
    bleClient->disconnect();
    return false;
  }
  if (!bleRxChar->subscribe(true, bleNotifyCb)) {
    bleClient->disconnect();
    return false;
  }
  bleLinkUp = true;
  return true;
}

static bool bleWriteStr(const String& s) {
  if (!bleLinkUp || !bleTxChar) return false;
  bool noResp = bleTxChar->canWriteNoResponse();
  return bleTxChar->writeValue((const uint8_t*)s.c_str(), s.length(), !noResp);
}

static String elmCmd(const String& cmd, uint32_t timeoutMs) {
  xSemaphoreTake(bleRxMutex, portMAX_DELAY);
  bleRxBuf = "";
  xSemaphoreGive(bleRxMutex);

  if (!bleWriteStr(cmd + "\r")) return "";
  uint32_t t0 = millis();
  while (millis() - t0 < timeoutMs && bleLinkUp) {
    xSemaphoreTake(bleRxMutex, portMAX_DELAY);
    int gt = bleRxBuf.indexOf('>');
    if (gt >= 0) {
      String out = bleRxBuf.substring(0, gt);
      bleRxBuf = "";
      xSemaphoreGive(bleRxMutex);
      return out;
    }
    xSemaphoreGive(bleRxMutex);
    vTaskDelay(pdMS_TO_TICKS(6));
  }
  xSemaphoreTake(bleRxMutex, portMAX_DELAY);
  String out = bleRxBuf;
  bleRxBuf = "";
  xSemaphoreGive(bleRxMutex);
  return out;
}

static void elmStreamBurst(uint32_t durMs) {
  xSemaphoreTake(bleRxMutex, portMAX_DELAY);
  bleRxBuf = "";
  xSemaphoreGive(bleRxMutex);

  if (!bleWriteStr("ATMA\r")) return;
  uint32_t t0 = millis();
  String acc = "";
  bool hitStop = false;

  while (millis() - t0 < durMs && bleLinkUp && !hitStop) {
    String chunk;
    xSemaphoreTake(bleRxMutex, portMAX_DELAY);
    if (bleRxBuf.length() > 0) { chunk = bleRxBuf; bleRxBuf = ""; }
    xSemaphoreGive(bleRxMutex);

    if (chunk.length() > 0) {
      for (size_t i = 0; i < chunk.length(); i++) {
        char c = chunk[i];
        if (c == '\r' || c == '\n') {
          if (acc.length() > 0) {
            if (acc.indexOf("BUFFER") >= 0 || acc.indexOf("STOPPED") >= 0 || acc.indexOf('>') >= 0) {
              hitStop = true;
            } else {
              parseCanLine(acc);
            }
            acc = "";
          }
        } else {
          acc += c;
        }
      }
    }
    vTaskDelay(pdMS_TO_TICKS(5));
  }

  // Stop ATMA cleanly
  if (!hitStop && bleLinkUp) {
    bleWriteStr("\r");
    uint32_t ts = millis();
    while (millis() - ts < 180 && bleLinkUp) {
      xSemaphoreTake(bleRxMutex, portMAX_DELAY);
      bool done = (bleRxBuf.indexOf('>') >= 0);
      if (done) bleRxBuf = "";
      xSemaphoreGive(bleRxMutex);
      if (done) break;
      vTaskDelay(pdMS_TO_TICKS(5));
    }
  }
}

static void readBatteryVoltage() {
  String r = elmCmd("ATRV", 450);
  int vIdx = r.indexOf('V');
  if (vIdx > 0) {
    String num = "";
    for (int i = vIdx - 1; i >= 0; i--) {
      char c = r[i];
      if ((c >= '0' && c <= '9') || c == '.') num = String(c) + num;
      else if (num.length() > 0) break;
    }
    double v = num.toDouble();
    if (v > 5.0 && v < 20.0) {
      xSemaphoreTake(stateMutex, portMAX_DELAY);
      live.voltage = v;
      daily.lastVolt = v;
      xSemaphoreGive(stateMutex);
    }
  }
}

// ---------------- Lightweight UDS DTC Scan & Clear ----------------
static String decodeDtc2(uint8_t b1, uint8_t b2) {
  static const char pfx[4] = { 'P', 'C', 'B', 'U' };
  char buf[8];
  snprintf(buf, sizeof(buf), "%c%X%X%X%X", pfx[(b1 >> 6) & 3], (b1 >> 4) & 3, b1 & 0xF, (b2 >> 4) & 0xF, b2 & 0xF);
  return String(buf);
}

static String runQuickDtcScan() {
  static const char* ECUS[][3] = {
    { "7E0", "7E8", "ECM" }, { "7E1", "7E9", "TCM" }, { "752", "772", "SRS Airbag" },
    { "740", "760", "ABS/VDC" }, { "743", "763", "Meter" }, { "744", "764", "HVAC" },
    { "745", "765", "BCM" }, { "747", "767", "EPS" }, { "74D", "76D", "IPDM" }
  };
  elmCmd("ATCAF1", 350);
  elmCmd("ATS1", 350);
  elmCmd("ATCRA", 350);
  elmCmd("ATCM 000", 350);
  elmCmd("ATCF 000", 350);

  String ecusJson = "[";
  String foundCodes = "";
  int totalDtcs = 0;

  for (int e = 0; e < 9; e++) {
    elmCmd(String("ATSH ") + ECUS[e][0], 300);
    elmCmd(String("ATCRA ") + ECUS[e][1], 300);
    elmCmd(String("ATFCSH ") + ECUS[e][0], 300);
    elmCmd("ATFCSD 300000", 300);
    elmCmd("ATFCSM 1", 300);

    String r = elmCmd("1902FF", 1100);
    if (r.indexOf("59 02") < 0 && r.indexOf("5902") < 0) {
      elmCmd("10C0", 500);
      r = elmCmd("1902FF", 1100);
      elmCmd("1081", 250);
    }
    bool online = (r.indexOf("NO DATA") < 0 && r.length() > 3);
    int ecuDtcs = 0;
    String dtcArr = "[";

    // Parse single-line hex bytes after 59 02 <mask>
    int pos = r.indexOf("59 02");
    if (pos >= 0) {
      String tail = r.substring(pos + 5);
      // Extract hex byte tokens
      uint8_t bytes[64];
      int nb = 0;
      for (size_t i = 0; i + 1 < tail.length() && nb < 64; i++) {
        int h1 = hexNib(tail[i]), h2 = hexNib(tail[i + 1]);
        if (h1 >= 0 && h2 >= 0) {
          bytes[nb++] = (uint8_t)((h1 << 4) | h2);
          i++;
        }
      }
      // bytes[0] = statusAvailabilityMask; then 4 bytes per DTC
      for (int i = 1; i + 3 < nb; i += 4) {
        if (bytes[i] == 0 && bytes[i + 1] == 0) continue;
        String code = decodeDtc2(bytes[i], bytes[i + 1]);
        uint8_t st = bytes[i + 3];
        if (ecuDtcs > 0) dtcArr += ',';
        dtcArr += "{\"code\":\"" + code + "\",\"statusHex\":\"0x" + String(st, HEX) + "\",\"active\":" + String((st & 0x09) ? "true" : "false") + "}";
        ecuDtcs++;
        totalDtcs++;
        if (foundCodes.length() > 0) foundCodes += ',';
        foundCodes += code;
      }
    }
    dtcArr += "]";
    if (e > 0) ecusJson += ',';
    ecusJson += "{\"txId\":\"" + String(ECUS[e][0]) + "\",\"name\":\"" + String(ECUS[e][2]) + "\",\"online\":" + String(online ? "true" : "false") + ",\"dtcCount\":" + String(ecuDtcs) + ",\"dtcs\":" + dtcArr + "}";
  }
  ecusJson += "]";

  // Restore passive CAN stream settings
  elmCmd("ATFCSM 0", 300);
  elmCmd("ATCRA", 300);
  elmCmd("ATS0", 300);
  elmCmd("ATD0", 300);
  elmCmd("ATH1", 300);
  elmCmd("ATCAF0", 300);

  xSemaphoreTake(stateMutex, portMAX_DELAY);
  live.dtcCount = totalDtcs;
  strncpy(live.dtcList, foundCodes.c_str(), sizeof(live.dtcList) - 1);
  xSemaphoreGive(stateMutex);

  return "{\"ok\":true,\"totalDtcs\":" + String(totalDtcs) + ",\"ecus\":" + ecusJson + "}";
}

// ---------------- OBD BLE FreeRTOS Task (Core 0) ----------------
static void obdTask(void* param) {
  NimBLEDevice::init("M37-ESP32");
  NimBLEDevice::setPower(ESP_PWR_LVL_P9);

  uint32_t rateStart = millis();
  uint32_t baseFrames = 0, baseRpm = 0, baseBody = 0;
  uint32_t slowStart = 0;
  int slowPhase = 0;

  while (true) {
    if (!bleLinkUp) {
      xSemaphoreTake(stateMutex, portMAX_DELAY);
      live.bleConnected = false;
      xSemaphoreGive(stateMutex);

      if (!bleConnectKonnwei()) {
        xSemaphoreTake(stateMutex, portMAX_DELAY);
        snprintf(live.status, sizeof(live.status), "Waiting for KONNWEI BLE...");
        xSemaphoreGive(stateMutex);
        vTaskDelay(pdMS_TO_TICKS(3000));
        continue;
      }

      xSemaphoreTake(stateMutex, portMAX_DELAY);
      snprintf(live.status, sizeof(live.status), "Init ELM327...");
      xSemaphoreGive(stateMutex);

      String z = elmCmd("ATZ", 3500);
      if (z.indexOf("ELM327") >= 0) {
        xSemaphoreTake(stateMutex, portMAX_DELAY);
        strncpy(live.adapter, "ELM327 v1.5", sizeof(live.adapter) - 1);
        xSemaphoreGive(stateMutex);
      }
      elmCmd("ATE0", 600);
      elmCmd("ATL0", 600);
      elmCmd("ATS0", 600);
      elmCmd("ATD0", 600);
      elmCmd("ATH1", 600);
      elmCmd("ATCAF0", 600);
      elmCmd("ATSP6", 600);
      readBatteryVoltage();

      xSemaphoreTake(stateMutex, portMAX_DELAY);
      live.bleConnected = true;
      snprintf(live.status, sizeof(live.status), "Live CAN (ESP32 BLE)");
      xSemaphoreGive(stateMutex);
      slowStart = millis();
    }

    // Check pending diagnostic job
    if (diagReq.pending) {
      if (strcmp(diagReq.kind, "scan") == 0) {
        diagReq.resultJson = runQuickDtcScan();
      } else if (strcmp(diagReq.kind, "clear") == 0) {
        elmCmd("ATCAF1", 300);
        elmCmd(String("ATSH ") + diagReq.arg1, 300);
        elmCmd("10C0", 400);
        String r = elmCmd("14FFFFFF", 900);
        elmCmd("1081", 250);
        elmCmd("ATS0", 300);
        elmCmd("ATCAF0", 300);
        diagReq.resultJson = "{\"ok\":true,\"message\":\"Clear sent to 0x" + String(diagReq.arg1) + "\",\"raw\":\"" + jsonEsc(r) + "\"}";
      } else {
        diagReq.resultJson = "{\"ok\":false,\"message\":\"Unsupported command\"}";
      }
      diagReq.pending = false;
      diagReq.done = true;
    }

    // Fast Infiniti M37 CAN Polling Bursts (balanced for shared BLE+Wi-Fi radio)
    elmCmd("ATCM 52B", 220); elmCmd("ATCF 100", 220);
    elmStreamBurst(200); // RPM + Speed + Wheels

    elmCmd("ATCM 56F", 220); elmCmd("ATCF 002", 220);
    elmStreamBurst(95);  // Steering + Brake Pressure

    elmCmd("ATCM 5D3", 220); elmCmd("ATCF 401", 220);
    elmStreamBurst(135); // Gear + Doors + Lights

    if (millis() - slowStart >= 2500) {
      slowStart = millis();
      if (slowPhase == 0) {
        readBatteryVoltage();
        elmCmd("ATCM 762", 220); elmCmd("ATCF 540", 220);
        elmStreamBurst(170); // Coolant + Ambient + HVAC
      } else {
        elmCmd("ATCM 780", 220); elmCmd("ATCF 580", 220);
        elmStreamBurst(170); // Odometer 0x5C5 + TPMS
      }
      slowPhase = (slowPhase + 1) % 2;
    }

    uint32_t dt = millis() - rateStart;
    if (dt >= 1000) {
      double sec = dt / 1000.0;
      xSemaphoreTake(stateMutex, portMAX_DELAY);
      live.fps = (live.totalFrames - baseFrames) / sec;
      live.rpmHz = (rpmFramesCnt - baseRpm) / sec;
      live.bodyHz = (bodyFramesCnt - baseBody) / sec;
      baseFrames = live.totalFrames;
      baseRpm = rpmFramesCnt;
      baseBody = bodyFramesCnt;
      xSemaphoreGive(stateMutex);
      rateStart = millis();
    }
    vTaskDelay(pdMS_TO_TICKS(5));
  }
}

// ---------------- 1 Hz Trip & Daily Speed Recorder ----------------
static void tickTripLogger() {
  static uint32_t lastTickMs = 0;
  uint32_t now = millis();
  if (now - lastTickMs < 1000) return;
  lastTickMs = now;

  xSemaphoreTake(stateMutex, portMAX_DELAY);
  bool conn = live.bleConnected;
  bool running = live.engineRunning || live.speedKmh > 1.0;
  double spd = live.speedKmh;
  double rpm = live.rpm;
  double cool = live.hasCoolant ? live.coolantC : -99;
  double volt = live.voltage;
  uint32_t odo = live.odometerKm;
  xSemaphoreGive(stateMutex);

  if (conn && running) {
    if (!curTrip.active) {
      memset(&curTrip, 0, sizeof(curTrip));
      curTrip.active = true;
      curTrip.startMillis = now;
      curTrip.startOdo = odo;
      curTrip.endOdo = odo;
      curTrip.maxCoolant = -99;
      curTrip.minVolt = 99;
      curTrip.sampleEverySec = 5;
    }
    curTrip.totalSecs++;
    if (odo > 0) curTrip.endOdo = odo;
    double stepKm = spd / 3600.0;
    curTrip.distKm += stepKm;
    daily.distKm += stepKm;
    if (spd > 1.0) {
      curTrip.movingSecs++;
      curTrip.speedSum += spd;
      daily.movingSecs++;
      daily.speedSum += spd;
      daily.avgSpeed = daily.speedSum / daily.movingSecs;
    }
    if (spd > curTrip.maxSpeed) curTrip.maxSpeed = spd;
    if (spd > daily.maxSpeed) daily.maxSpeed = spd;
    if (rpm > curTrip.maxRpm) curTrip.maxRpm = rpm;
    if (cool > curTrip.maxCoolant) curTrip.maxCoolant = cool;
    if (volt > 5.0 && volt < curTrip.minVolt) curTrip.minVolt = volt;

    // Record speed-over-time bucket (auto-decimates if trip > 30 min so whole trip always fits!)
    uint16_t spInt = (uint16_t)min(255.0, round(spd));
    if (spInt > curTrip.maxInBucket) curTrip.maxInBucket = spInt;
    curTrip.secAccum++;
    if (curTrip.secAccum >= curTrip.sampleEverySec) {
      if (curTrip.ptCount >= MAX_TRIP_POINTS) {
        // Halve resolution smoothly so long highway drives keep full timeline
        int k = 0;
        for (int i = 0; i + 1 < curTrip.ptCount; i += 2) {
          curTrip.speedPts[k++] = max(curTrip.speedPts[i], curTrip.speedPts[i + 1]);
        }
        curTrip.ptCount = k;
        curTrip.sampleEverySec *= 2;
      }
      curTrip.speedPts[curTrip.ptCount++] = (uint8_t)curTrip.maxInBucket;
      curTrip.secAccum = 0;
      curTrip.maxInBucket = 0;
    }

    // Periodically persist daily stats every 60s
    if (curTrip.totalSecs % 60 == 0) saveDailyStats();
  } else if (curTrip.active) {
    // Wait 12 seconds of engine-off before closing trip
    static int offSecs = 0;
    offSecs++;
    if (offSecs >= 12) {
      appendTripToFlash(curTrip);
      curTrip.active = false;
      offSecs = 0;
    }
  }
}

// ---------------- Multi-Wi-Fi Strongest-Signal Home Assistant MQTT Sync ----------------
static void publishHaDiscovery(const char* objId, const char* name, const char* valTpl,
                               const char* unit, const char* devClass, const char* stateClass,
                               const char* icon, const char* attrTopic = nullptr) {
  String topic = "homeassistant/sensor/infiniti_m37_y51/" + String(objId) + "/config";
  String p = "{\"name\":\"" + String(name) + "\""
    + ",\"uniq_id\":\"infiniti_m37_y51_" + String(objId) + "\""
    + ",\"stat_t\":\"infiniti_m37/state\""
    + ",\"val_tpl\":\"" + String(valTpl) + "\"";
  if (unit && strlen(unit) > 0) p += ",\"unit_of_meas\":\"" + String(unit) + "\"";
  if (devClass && strlen(devClass) > 0) p += ",\"dev_cla\":\"" + String(devClass) + "\"";
  if (stateClass && strlen(stateClass) > 0) p += ",\"stat_cla\":\"" + String(stateClass) + "\"";
  if (icon && strlen(icon) > 0) p += ",\"ic\":\"" + String(icon) + "\"";
  if (attrTopic && strlen(attrTopic) > 0) p += ",\"json_attr_t\":\"" + String(attrTopic) + "\"";
  p += ",\"dev\":{\"ids\":[\"infiniti_m37_y51\"],\"name\":\"2012 Infiniti M37 (Y51)\",\"mf\":\"Infiniti\",\"mdl\":\"M37 (Y51) VQ37VHR\",\"sw\":\"ESP32-1.0\"}}";
  mqtt.publish(topic.c_str(), p.c_str(), true);
}

static bool syncToHomeAssistant(bool includeCurrentTrip) {
  if (cfg.mqttHost.isEmpty()) {
    lastSyncStatus = "MQTT host not configured yet";
    return false;
  }
  bool hasAnyWifi = false;
  for (int i = 0; i < 3; i++) if (cfg.wifiSsid[i].length() > 0) hasAnyWifi = true;
  if (!hasAnyWifi) {
    lastSyncStatus = "No Home Wi-Fi SSID configured";
    return false;
  }

  haSyncInProgress = true;
  lastSyncStatus = "Scanning saved 2.4GHz Wi-Fi...";

  // Scan and choose the strongest configured 2.4 GHz network
  int bestIdx = -1;
  int bestRssi = -999;
  int n = WiFi.scanNetworks(false, false, false, 200);
  for (int i = 0; i < n; i++) {
    String found = WiFi.SSID(i);
    int rssi = WiFi.RSSI(i);
    for (int k = 0; k < 3; k++) {
      if (cfg.wifiSsid[k].length() > 0 && found == cfg.wifiSsid[k] && rssi > bestRssi) {
        bestRssi = rssi;
        bestIdx = k;
      }
    }
  }
  WiFi.scanDelete();

  if (bestIdx < 0) {
    lastSyncStatus = "No saved Home Wi-Fi in range";
    haSyncInProgress = false;
    return false;
  }

  lastSyncStatus = "Connecting to " + cfg.wifiSsid[bestIdx] + " (" + String(bestRssi) + " dBm)...";
  WiFi.begin(cfg.wifiSsid[bestIdx].c_str(), cfg.wifiPass[bestIdx].c_str());

  uint32_t t0 = millis();
  while (WiFi.status() != WL_CONNECTED && millis() - t0 < 9000) {
    delay(150);
  }
  if (WiFi.status() != WL_CONNECTED) {
    lastSyncStatus = "Failed connecting to " + cfg.wifiSsid[bestIdx];
    haSyncInProgress = false;
    return false;
  }

  lastConnectedSsid = cfg.wifiSsid[bestIdx];
  lastWifiRssi = WiFi.RSSI();

  // Grab real NTP clock time for date rollover & timestamping
  configTime(cfg.tzOffsetSec, 0, "pool.ntp.org", "time.google.com");
  struct tm tmNow;
  if (getLocalTime(&tmNow, 2500)) {
    char dateBuf[16], timeBuf[24];
    strftime(dateBuf, sizeof(dateBuf), "%Y-%m-%d", &tmNow);
    strftime(timeBuf, sizeof(timeBuf), "%Y-%m-%d %H:%M:%S", &tmNow);
    lastSyncTime = String(timeBuf);
    // Reset daily totals if it's a new calendar day
    if (daily.dateStr != String(dateBuf)) {
      daily.dateStr = String(dateBuf);
      daily.distKm = 0; daily.maxSpeed = 0; daily.avgSpeed = 0;
      daily.speedSum = 0; daily.movingSecs = 0; daily.tripCount = 0;
      saveDailyStats();
    }
  }

  // Snapshot active trip if requested manually
  if (includeCurrentTrip && curTrip.active && curTrip.totalSecs >= 10) {
    appendTripToFlash(curTrip);
    curTrip.active = false;
  }

  // Connect to Home Assistant MQTT Broker
  lastSyncStatus = "Connecting MQTT " + cfg.mqttHost + "...";
  mqtt.setServer(cfg.mqttHost.c_str(), cfg.mqttPort);
  mqtt.setBufferSize(2048);

  bool mqOk = cfg.mqttUser.length() > 0
    ? mqtt.connect("infiniti_m37_esp32", cfg.mqttUser.c_str(), cfg.mqttPass.c_str())
    : mqtt.connect("infiniti_m37_esp32");

  if (!mqOk) {
    lastSyncStatus = "MQTT connect failed (rc=" + String(mqtt.state()) + ")";
    haSyncInProgress = false;
    return false;
  }

  // 1. Publish Home Assistant MQTT Auto-Discovery configs (creates native Device!)
  publishHaDiscovery("odometer",       "Odometer",           "{{ value_json.odometer_km }}",    "km",   "distance",        "total_increasing", "mdi:counter");
  publishHaDiscovery("battery",        "Battery Voltage",    "{{ value_json.battery_v }}",      "V",    "voltage",         "measurement",      "mdi:car-battery");
  publishHaDiscovery("coolant",        "Coolant Temp",       "{{ value_json.coolant_c }}",      "°C",   "temperature",     "measurement",      "mdi:coolant-temperature");
  publishHaDiscovery("ambient",        "Outside Temp",       "{{ value_json.ambient_c }}",      "°C",   "temperature",     "measurement",      "mdi:thermometer");
  publishHaDiscovery("daily_dist",     "Today Distance",     "{{ value_json.daily_dist_km }}",  "km",   "distance",        "total_increasing", "mdi:map-marker-distance");
  publishHaDiscovery("daily_max_spd",  "Today Max Speed",    "{{ value_json.daily_max_kmh }}",  "km/h", "speed",           "measurement",      "mdi:speedometer");
  publishHaDiscovery("daily_avg_spd",  "Today Avg Speed",    "{{ value_json.daily_avg_kmh }}",  "km/h", "speed",           "measurement",      "mdi:speedometer-medium");
  publishHaDiscovery("daily_trips",    "Today Trips",        "{{ value_json.daily_trips }}",    "",     "",                "total_increasing", "mdi:car-clock");
  publishHaDiscovery("dtc_count",      "Fault Codes",        "{{ value_json.dtc_count }}",      "",     "",                "measurement",      "mdi:car-wrench", "infiniti_m37/state");
  publishHaDiscovery("wifi_rssi",      "Driveway Wi-Fi",     "{{ value_json.wifi_rssi }}",      "dBm",  "signal_strength", "measurement",      "mdi:wifi");
  publishHaDiscovery("last_trip",      "Last Trip Distance", "{{ value_json.last_trip_km }}",   "km",   "distance",        "measurement",      "mdi:road-variant", "infiniti_m37/last_trip");
  publishHaDiscovery("last_sync",      "Last Sync",          "{{ value_json.last_sync }}",      "",     "",                "",                 "mdi:cloud-check");

  // 2. Publish unsynced trips (and retain latest trip with speed-over-time array!)
  String latestTripJson = "";
  int pushedTrips = 0;
  if (LittleFS.exists("/trips.jsonl")) {
    File f = LittleFS.open("/trips.jsonl", "r");
    if (f) {
      while (f.available()) {
        String line = f.readStringUntil('\n');
        line.trim();
        if (line.length() < 8) continue;
        latestTripJson = line;
        if (line.indexOf("\"synced\":false") >= 0) {
          mqtt.publish("infiniti_m37/trip_log", line.c_str(), false);
          pushedTrips++;
          mqtt.loop();
          delay(25);
        }
      }
      f.close();
    }
  }
  if (latestTripJson.length() > 0) {
    mqtt.publish("infiniti_m37/last_trip", latestTripJson.c_str(), true);
  }

  // Extract last trip distance for main state payload
  double lastTripKm = 0;
  int dIdx = latestTripJson.indexOf("\"distKm\":");
  if (dIdx >= 0) lastTripKm = latestTripJson.substring(dIdx + 9).toDouble();

  xSemaphoreTake(stateMutex, portMAX_DELAY);
  uint32_t odo = live.odometerKm > 0 ? live.odometerKm : daily.lastOdo;
  double volt = live.voltage > 0 ? live.voltage : daily.lastVolt;
  double cool = live.hasCoolant ? live.coolantC : daily.lastCoolant;
  double amb = live.hasAmbient ? live.ambientC : daily.lastAmbient;
  int dtcC = live.dtcCount;
  String dtcL = String(live.dtcList);
  xSemaphoreGive(stateMutex);

  // 3. Publish retained vehicle state JSON
  String stateJson = "{\"odometer_km\":" + String(odo)
    + ",\"battery_v\":" + String(volt, 1)
    + ",\"coolant_c\":" + String(cool, 0)
    + ",\"ambient_c\":" + String(amb, 1)
    + ",\"daily_dist_km\":" + String(daily.distKm, 2)
    + ",\"daily_max_kmh\":" + String(daily.maxSpeed, 1)
    + ",\"daily_avg_kmh\":" + String(daily.avgSpeed, 1)
    + ",\"daily_trips\":" + String(daily.tripCount)
    + ",\"last_trip_km\":" + String(lastTripKm, 2)
    + ",\"dtc_count\":" + String(dtcC)
    + ",\"dtc_codes\":\"" + jsonEsc(dtcL) + "\""
    + ",\"wifi_ssid\":\"" + jsonEsc(lastConnectedSsid) + "\""
    + ",\"wifi_rssi\":" + String(lastWifiRssi)
    + ",\"last_sync\":\"" + jsonEsc(lastSyncTime) + "\"}";

  mqtt.publish("infiniti_m37/state", stateJson.c_str(), true);
  mqtt.loop();
  delay(120);
  mqtt.disconnect();

  markAllTripsSynced();
  lastSyncStatus = "Synced " + String(pushedTrips) + " trip(s) via " + lastConnectedSsid + " (" + String(lastWifiRssi) + " dBm)";
  haSyncInProgress = false;
  return true;
}

// ---------------- Build Live Dashboard JSON (100% Compatible with M37 Dashboard!) ----------------
static String buildStateJson() {
  xSemaphoreTake(stateMutex, portMAX_DELAY);
  String s;
  s.reserve(1600);
  s += "{\"ts\":" + String(millis())
    + ",\"connected\":" + String(live.bleConnected ? "true" : "false")
    + ",\"status\":\"" + jsonEsc(String(live.status)) + "\""
    + ",\"mode\":\"" + String(live.pollMode) + "\""
    + ",\"device\":\"ESP32-M37\",\"mac\":\"" + jsonEsc(cfg.obdMac) + "\""
    + ",\"adapter\":\"" + String(live.adapter) + "\",\"protocol\":\"ISO 15765-4 (CAN 11/500)\""
    + ",\"totalFrames\":" + String(live.totalFrames)
    + ",\"fps\":" + String(live.fps, 1)
    + ",\"rpmHz\":" + String(live.rpmHz, 1)
    + ",\"bodyHz\":" + String(live.bodyHz, 1)
    + ",\"dtcCount\":" + String(live.dtcCount)
    + ",\"esp32\":true,\"pendingTrips\":" + String(pendingTripFiles)
    + ",\"syncStatus\":\"" + jsonEsc(lastSyncStatus) + "\""
    + ",\"metrics\":{"
    + "\"rpm\":" + String((int)round(live.rpm))
    + ",\"speedKmh\":" + String(live.speedKmh, 1)
    + ",\"speedClusterKmh\":" + String(live.speedKmh, 1)
    + ",\"speedMph\":" + String(live.speedMph, 1)
    + ",\"odometerKm\":" + String(live.odometerKm > 0 ? live.odometerKm : daily.lastOdo)
    + ",\"voltage\":" + String(live.voltage, 1)
    + ",\"gear\":\"" + String(live.gear) + "\""
    + ",\"throttlePct\":" + String(live.throttlePct, 1)
    + ",\"engineLoadRaw\":" + String(live.engineLoadRaw)
    + ",\"coolantC\":" + (live.hasCoolant ? String(live.coolantC, 0) : "null")
    + ",\"ambientC\":" + (live.hasAmbient ? String(live.ambientC, 1) : "null")
    + ",\"steeringDeg\":" + String(live.steeringDeg, 1)
    + ",\"steeringRate\":" + String(live.steeringRate, 1)
    + ",\"brakePedal\":" + String(live.brakePedal ? "true" : "false")
    + ",\"brakePressure\":" + String(live.brakePressure)
    + ",\"accelG\":" + String(live.accelG, 2)
    + ",\"handbrake\":" + String(live.handbrake ? "true" : "false")
    + ",\"engineRunning\":" + String(live.engineRunning ? "true" : "false")
    + ",\"acOn\":" + String(live.acOn ? "true" : "false")
    + ",\"hvacOn\":" + String(live.hvacOn ? "true" : "false")
    + ",\"hvacBlower\":" + String(live.hvacBlower)
    + ",\"cruiseSetKmh\":" + String(live.cruiseSetKmh)
    + ",\"tcsOff\":" + String(live.tcsOff ? "true" : "false")
    + ",\"oilWarning\":" + String(live.oilWarning ? "true" : "false")
    + ",\"keyPresent\":" + String(live.keyPresent ? "true" : "false")
    + ",\"transRpm\":" + String(live.transRpm)
    + ",\"wheels\":{\"fl\":" + String(live.wFL, 1) + ",\"fr\":" + String(live.wFR, 1) + ",\"rl\":" + String(live.wRL, 1) + ",\"rr\":" + String(live.wRR, 1) + "}"
    + ",\"tpms\":{\"fl\":" + String(live.tpFL, 1) + ",\"fr\":" + String(live.tpFR, 1) + ",\"rl\":" + String(live.tpRL, 1) + ",\"rr\":" + String(live.tpRR, 1) + "}"
    + ",\"doors\":{\"fl\":" + String(live.doorFL ? "true" : "false") + ",\"fr\":" + String(live.doorFR ? "true" : "false")
    + ",\"rl\":" + String(live.doorRL ? "true" : "false") + ",\"rr\":" + String(live.doorRR ? "true" : "false") + ",\"trunk\":" + String(live.trunk ? "true" : "false") + "}"
    + ",\"lights\":{\"parking\":" + String(live.lPark ? "true" : "false") + ",\"lowBeam\":" + String(live.lLow ? "true" : "false")
    + ",\"highBeam\":" + String(live.lHigh ? "true" : "false") + ",\"turnLeft\":" + String(live.tLeft ? "true" : "false")
    + ",\"turnRight\":" + String(live.tRight ? "true" : "false") + ",\"acc\":" + String(live.acc ? "true" : "false") + ",\"ign\":" + String(live.ign ? "true" : "false") + "}"
    + "},\"frames\":[";

  uint32_t now = millis();
  for (int i = 0; i < canFrameCount; i++) {
    if (i > 0) s += ',';
    char hex[28]; int hp = 0;
    for (int b = 0; b < canFrames[i].dlc; b++) {
      hp += snprintf(hex + hp, sizeof(hex) - hp, "%s%02X", b > 0 ? " " : "", canFrames[i].data[b]);
    }
    s += "{\"id\":\"" + String(canFrames[i].id) + "\",\"dlc\":" + String(canFrames[i].dlc)
      + ",\"hex\":\"" + String(hex) + "\",\"count\":" + String(canFrames[i].count)
      + ",\"ageMs\":" + String(now - canFrames[i].lastMs) + "}";
  }
  s += "]}";
  xSemaphoreGive(stateMutex);
  return s;
}

// ---------------- Embedded ESP32 Web Setup & Trip Replay Portal (http://192.168.4.1/) ----------------
static const char PORTAL_HTML[] PROGMEM = R"HTML(<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>2012 Infiniti M37 — ESP32 Hub</title>
<style>
body{margin:0;background:#070c17;color:#f1f5f9;font-family:system-ui,-apple-system,sans-serif;padding:14px;max-width:860px;margin:auto}
h1{font-size:18px;margin:0 0 10px;color:#38bdf8;display:flex;justify-content:space-between;align-items:center}
.card{background:#0f172a;border:1px solid rgba(148,163,184,.2);border-radius:12px;padding:14px;margin-bottom:12px}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(130px,1fr));gap:8px}
.tile{background:#070c17;border:1px solid rgba(148,163,184,.15);border-radius:8px;padding:9px}
.lbl{font-size:10px;color:#94a3b8;text-transform:uppercase}.val{font-size:20px;font-weight:800;font-family:monospace;margin-top:2px}
label{display:block;font-size:11px;color:#94a3b8;margin:8px 0 3px}
input{width:100%;box-sizing:border-box;background:#070c17;color:#f8fafc;border:1px solid #334155;border-radius:8px;padding:8px 10px;font-family:monospace}
.row{display:grid;grid-template-columns:1fr 1fr;gap:8px}
button{background:linear-gradient(135deg,#0ea5e9,#4f46e5);color:#fff;border:none;border-radius:8px;padding:9px 14px;font-weight:700;cursor:pointer;margin-top:8px}
button.sec{background:#1e293b;border:1px solid #334155}
canvas{width:100%;height:150px;background:#070c17;border-radius:8px;border:1px solid #1e293b;margin-top:8px}
.pill{font-size:11px;font-family:monospace;padding:3px 8px;border-radius:99px;background:#1e293b;color:#38bdf8}
.wifi-item{display:flex;justify-content:space-between;padding:6px 8px;border-bottom:1px solid #1e293b;font-family:monospace;font-size:12px;cursor:pointer}
.wifi-item:hover{background:#1e293b}
</style></head><body>
<h1><span>2012 INFINITI M37 · ESP32 HUB</span><span class="pill" id="st">Loading...</span></h1>

<div class="card">
  <div class="grid">
    <div class="tile"><div class="lbl">Speed</div><div class="val" id="vSpd">0 km/h</div></div>
    <div class="tile"><div class="lbl">RPM</div><div class="val" id="vRpm">0</div></div>
    <div class="tile"><div class="lbl">Gear</div><div class="val" id="vGear">--</div></div>
    <div class="tile"><div class="lbl">Battery</div><div class="val" id="vVolt">--V</div></div>
    <div class="tile"><div class="lbl">Coolant</div><div class="val" id="vCool">--°C</div></div>
    <div class="tile"><div class="lbl">Today Dist</div><div class="val" id="vDist">0.0 km</div></div>
  </div>
  <div style="margin-top:10px;display:flex;gap:8px;flex-wrap:wrap;align-items:center">
    <button onclick="doSync()">Sync to Home Assistant Now</button>
    <button class="sec" onclick="loadTrips()">Refresh Trips</button>
    <span style="font-family:monospace;font-size:12px;color:#94a3b8" id="syncMsg">--</span>
  </div>
</div>

<div class="card">
  <div style="display:flex;justify-content:space-between;align-items:center">
    <strong>Recorded Speed-Over-Time Trips</strong>
    <span class="pill" id="tripCount">0 trips</span>
  </div>
  <canvas id="tripChart" width="760" height="150"></canvas>
  <div id="tripList" style="font-family:monospace;font-size:12px;margin-top:8px;color:#cbd5e1"></div>
</div>

<div class="card">
  <div style="display:flex;justify-content:space-between;align-items:center">
    <strong>Wi-Fi &amp; Home Assistant MQTT Setup</strong>
    <button class="sec" style="margin:0;padding:5px 10px" onclick="scanWifi()">Scan 2.4GHz Wi-Fi Signal</button>
  </div>
  <div id="wifiScan" style="margin-top:6px"></div>
  <div class="row">
    <div><label>Home Wi-Fi #1 (2.4 GHz SSID)</label><input id="s0"></div>
    <div><label>Password #1</label><input id="p0" type="password"></div>
  </div>
  <div class="row">
    <div><label>Backup Wi-Fi #2 (Extender / Garage)</label><input id="s1"></div>
    <div><label>Password #2</label><input id="p1" type="password"></div>
  </div>
  <div class="row">
    <div><label>Backup Wi-Fi #3 (Phone Hotspot)</label><input id="s2"></div>
    <div><label>Password #3</label><input id="p2" type="password"></div>
  </div>
  <div class="row">
    <div><label>Home Assistant MQTT Broker IP</label><input id="mh" placeholder="192.168.1.50"></div>
    <div><label>MQTT Port</label><input id="mp" value="1883"></div>
  </div>
  <div class="row">
    <div><label>MQTT Username</label><input id="mu"></div>
    <div><label>MQTT Password</label><input id="mw" type="password"></div>
  </div>
  <div class="row">
    <div><label>KONNWEI BLE MAC</label><input id="mac" value="7B:B7:10:07:15:04"></div>
    <div><label>Timezone Offset (hours, e.g. 3)</label><input id="tz" value="3"></div>
  </div>
  <button onclick="saveCfg()">Save Settings</button>
  <span id="cfgMsg" style="margin-left:10px;font-family:monospace;font-size:12px;color:#34d399"></span>
</div>

<script>
async function poll(){
  try{
    const d=await (await fetch('/api/state')).json();
    const m=d.metrics||{};
    document.getElementById('st').textContent=d.status;
    document.getElementById('vSpd').textContent=Math.round(m.speedKmh||0)+' km/h';
    document.getElementById('vRpm').textContent=Math.round(m.rpm||0);
    document.getElementById('vGear').textContent=m.gear||'--';
    document.getElementById('vVolt').textContent=(m.voltage||0).toFixed(1)+'V';
    document.getElementById('vCool').textContent=m.coolantC!==null?(m.coolantC+'°C'):'--';
    document.getElementById('syncMsg').textContent=d.syncStatus+' (Pending: '+d.pendingTrips+')';
  }catch(e){}
}
async function loadCfg(){
  const c=await (await fetch('/api/config')).json();
  ['s0','s1','s2'].forEach((id,i)=>document.getElementById(id).value=c.ssids[i]||'');
  document.getElementById('mh').value=c.mqttHost||'';
  document.getElementById('mp').value=c.mqttPort||1883;
  document.getElementById('mu').value=c.mqttUser||'';
  document.getElementById('mac').value=c.obdMac||'7B:B7:10:07:15:04';
  document.getElementById('tz').value=(c.tzOffsetSec||10800)/3600;
  document.getElementById('vDist').textContent=(c.dailyDist||0).toFixed(1)+' km';
}
async function saveCfg(){
  const q=new URLSearchParams({
    s0:s0.value,p0:p0.value,s1:s1.value,p1:p1.value,s2:s2.value,p2:p2.value,
    mh:mh.value,mp:mp.value,mu:mu.value,mw:mw.value,mac:mac.value,tz:Math.round(Number(tz.value||3)*3600)
  });
  const r=await (await fetch('/api/config?'+q.toString())).json();
  document.getElementById('cfgMsg').textContent=r.message||'Saved!';
}
async function scanWifi(){
  document.getElementById('wifiScan').innerHTML='<div style="font-size:12px;color:#94a3b8">Scanning 2.4GHz networks...</div>';
  const d=await (await fetch('/api/wifi_scan')).json();
  document.getElementById('wifiScan').innerHTML=(d.nets||[]).map(n=>
    `<div class="wifi-item" onclick="pickWifi('${n.ssid.replace(/'/g,"\\'")}')"><span>${n.ssid}</span><span style="color:${n.rssi>-70?'#34d399':(n.rssi>-82?'#fbbf24':'#f87171')}">${n.rssi} dBm</span></div>`
  ).join('')||'No 2.4GHz Wi-Fi found';
}
function pickWifi(s){
  if(!s0.value) s0.value=s; else if(!s1.value) s1.value=s; else s2.value=s;
}
async function doSync(){
  document.getElementById('syncMsg').textContent='Syncing to Home Assistant...';
  const r=await (await fetch('/api/sync')).json();
  document.getElementById('syncMsg').textContent=r.status||'Done';
  loadTrips();
}
function drawPts(pts){
  const c=document.getElementById('tripChart'),g=c.getContext('2d');
  g.clearRect(0,0,c.width,c.height);
  if(!pts||pts.length<2){g.fillStyle='#64748b';g.fillText('No speed points yet — drive to record!',16,78);return;}
  const mx=Math.max(60,...pts);
  g.strokeStyle='#38bdf8';g.lineWidth=2.5;g.beginPath();
  pts.forEach((v,i)=>{const x=10+(i/(pts.length-1))*(c.width-20),y=c.height-14-(v/mx)*(c.height-28);i?g.lineTo(x,y):g.moveTo(x,y);});
  g.stroke();
}
async function loadTrips(){
  const d=await (await fetch('/api/trips')).json();
  const list=d.trips||[];
  document.getElementById('tripCount').textContent=list.length+' trips';
  document.getElementById('vDist').textContent=(d.dailyDist||0).toFixed(1)+' km';
  if(list.length>0) drawPts(list[list.length-1].pts);
  document.getElementById('tripList').innerHTML=list.slice().reverse().slice(0,10).map((t,i)=>
    `<div class="wifi-item" onclick='drawPts(${JSON.stringify(t.pts||[])})'><span>#${t.id} · ${t.distKm} km · Max ${t.maxSpd} · Avg ${t.avgSpd} km/h (${Math.round(t.durSec/60)}m)</span><span style="color:${t.synced?'#34d399':'#fbbf24'}">${t.synced?'SYNCED':'PENDING'}</span></div>`
  ).join('')||'No saved trips yet.';
}
loadCfg();loadTrips();poll();setInterval(poll,700);
</script></body></html>)HTML";

// ---------------- Non-Blocking HTTP + SSE Server ----------------
static void sendHttp(WiFiClient& c, const char* mime, const String& body) {
  c.printf("HTTP/1.1 200 OK\r\nContent-Type: %s\r\nAccess-Control-Allow-Origin: *\r\nCache-Control: no-cache\r\nContent-Length: %u\r\nConnection: close\r\n\r\n",
           mime, (unsigned)body.length());
  c.print(body);
  c.stop();
}

static void handleHttpClient(WiFiClient c) {
  c.setTimeout(300);
  String reqLine = c.readStringUntil('\n');
  reqLine.trim();
  if (reqLine.length() < 4) { c.stop(); return; }
  while (c.available()) {
    String h = c.readStringUntil('\n');
    if (h == "\r" || h.length() == 0) break;
  }

  int sp1 = reqLine.indexOf(' ');
  int sp2 = reqLine.indexOf(' ', sp1 + 1);
  String rawUrl = (sp1 > 0 && sp2 > sp1) ? reqLine.substring(sp1 + 1, sp2) : "/";
  String path = rawUrl, query = "";
  int qIdx = rawUrl.indexOf('?');
  if (qIdx >= 0) { path = rawUrl.substring(0, qIdx); query = rawUrl.substring(qIdx + 1); }

  if (path == "/api/stream") {
    c.setNoDelay(true);
    c.print("HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nCache-Control: no-cache\r\nConnection: keep-alive\r\nAccess-Control-Allow-Origin: *\r\n\r\n");
    c.print("data: " + buildStateJson() + "\n\n");
    for (int i = 0; i < MAX_SSE; i++) {
      if (!sseClients[i] || !sseClients[i].connected()) {
        sseClients[i] = c;
        return;
      }
    }
    sseClients[0].stop();
    sseClients[0] = c;
    return;
  }

  if (path == "/" || path == "/index.html") {
    c.print("HTTP/1.1 200 OK\r\nContent-Type: text/html; charset=utf-8\r\nAccess-Control-Allow-Origin: *\r\nConnection: close\r\n\r\n");
    c.print(FPSTR(PORTAL_HTML));
    c.stop();
    return;
  }

  if (path == "/api/state") {
    sendHttp(c, "application/json", buildStateJson());
    return;
  }

  if (path == "/api/config") {
    if (query.length() > 0) {
      String v;
      for (int i = 0; i < 3; i++) {
        v = getQueryParam(query, ("s" + String(i)).c_str()); cfg.wifiSsid[i] = v;
        v = getQueryParam(query, ("p" + String(i)).c_str()); if (v.length() > 0) cfg.wifiPass[i] = v;
      }
      cfg.mqttHost = getQueryParam(query, "mh");
      v = getQueryParam(query, "mp"); if (v.length() > 0) cfg.mqttPort = (uint16_t)v.toInt();
      cfg.mqttUser = getQueryParam(query, "mu");
      v = getQueryParam(query, "mw"); if (v.length() > 0) cfg.mqttPass = v;
      v = getQueryParam(query, "mac"); if (v.length() >= 11) cfg.obdMac = v;
      v = getQueryParam(query, "tz"); if (v.length() > 0) cfg.tzOffsetSec = v.toInt();
      saveConfig();
      sendHttp(c, "application/json", "{\"ok\":true,\"message\":\"Saved to ESP32 flash!\"}");
      return;
    }
    String js = "{\"obdMac\":\"" + jsonEsc(cfg.obdMac) + "\",\"ssids\":[\"" + jsonEsc(cfg.wifiSsid[0])
      + "\",\"" + jsonEsc(cfg.wifiSsid[1]) + "\",\"" + jsonEsc(cfg.wifiSsid[2]) + "\"]"
      + ",\"mqttHost\":\"" + jsonEsc(cfg.mqttHost) + "\",\"mqttPort\":" + String(cfg.mqttPort)
      + ",\"mqttUser\":\"" + jsonEsc(cfg.mqttUser) + "\",\"tzOffsetSec\":" + String(cfg.tzOffsetSec)
      + ",\"dailyDist\":" + String(daily.distKm, 2) + "}";
    sendHttp(c, "application/json", js);
    return;
  }

  if (path == "/api/wifi_scan") {
    int n = WiFi.scanNetworks(false, false, false, 200);
    String js = "{\"nets\":[";
    for (int i = 0; i < n && i < 15; i++) {
      if (i > 0) js += ',';
      js += "{\"ssid\":\"" + jsonEsc(WiFi.SSID(i)) + "\",\"rssi\":" + String(WiFi.RSSI(i)) + "}";
    }
    js += "]}";
    WiFi.scanDelete();
    sendHttp(c, "application/json", js);
    return;
  }

  if (path == "/api/trips") {
    String js = "{\"dailyDist\":" + String(daily.distKm, 2)
      + ",\"dailyMax\":" + String(daily.maxSpeed, 1)
      + ",\"dailyAvg\":" + String(daily.avgSpeed, 1)
      + ",\"pending\":" + String(pendingTripFiles) + ",\"trips\":[";
    bool first = true;
    if (LittleFS.exists("/trips.jsonl")) {
      File f = LittleFS.open("/trips.jsonl", "r");
      if (f) {
        while (f.available()) {
          String ln = f.readStringUntil('\n');
          ln.trim();
          if (ln.length() < 8) continue;
          if (!first) js += ',';
          first = false;
          js += ln;
        }
        f.close();
      }
    }
    js += "]}";
    sendHttp(c, "application/json", js);
    return;
  }

  if (path == "/api/sync") {
    bool ok = syncToHomeAssistant(true);
    sendHttp(c, "application/json", "{\"ok\":" + String(ok ? "true" : "false") + ",\"status\":\"" + jsonEsc(lastSyncStatus) + "\"}");
    return;
  }

  if (path == "/api/diag/scan" || path == "/api/diag/clear") {
    if (!bleLinkUp) {
      sendHttp(c, "application/json", "{\"ok\":false,\"message\":\"KONNWEI BLE not connected\"}");
      return;
    }
    diagReq.done = false;
    strcpy(diagReq.kind, path.endsWith("scan") ? "scan" : "clear");
    String ecu = getQueryParam(query, "ecu");
    if (ecu.isEmpty()) ecu = "752";
    strncpy(diagReq.arg1, ecu.c_str(), sizeof(diagReq.arg1) - 1);
    diagReq.pending = true;
    uint32_t t0 = millis();
    while (!diagReq.done && millis() - t0 < 18000) delay(30);
    sendHttp(c, "application/json", diagReq.done ? diagReq.resultJson : "{\"ok\":false,\"message\":\"Scan timeout\"}");
    return;
  }

  if (path == "/api/mode") {
    String m = getQueryParam(query, "set");
    if (m.length() > 0) {
      xSemaphoreTake(stateMutex, portMAX_DELAY);
      strncpy(live.pollMode, m.c_str(), sizeof(live.pollMode) - 1);
      xSemaphoreGive(stateMutex);
    }
    sendHttp(c, "application/json", "{\"ok\":true}");
    return;
  }

  sendHttp(c, "application/json", "{\"ok\":false,\"error\":\"Not found\"}");
}

// ---------------- Setup & Main Loop (Core 1) ----------------
void setup() {
  Serial.begin(115200);
  delay(200);
  Serial.println("\n=== 2012 Infiniti M37 (Y51) ESP32 OBD Hub ===");

  stateMutex = xSemaphoreCreateMutex();
  bleRxMutex = xSemaphoreCreateMutex();

  if (!LittleFS.begin(true)) {
    Serial.println("[FS] LittleFS mount failed");
  }
  loadConfig();
  pendingTripFiles = countPendingTrips();

  // Simultaneous AP (Head Unit) + STA (Home Wi-Fi for HA MQTT sync)
  WiFi.mode(WIFI_AP_STA);
  WiFi.softAP(AP_SSID, AP_PASS, 6);
  Serial.print("[WiFi] AP ready: "); Serial.print(AP_SSID);
  Serial.print(" @ http://"); Serial.println(WiFi.softAPIP());

  httpServer.begin();

  // Launch Konnwei BLE + CAN polling task on Core 0
  xTaskCreatePinnedToCore(obdTask, "M37ObdBle", 8192, nullptr, 1, nullptr, 0);
}

void loop() {
  // 1. Accept incoming HTTP / SSE clients
  WiFiClient client = httpServer.available();
  if (client) {
    handleHttpClient(client);
  }

  // 2. Push live SSE telemetry to connected Head Unit / Dashboard (~10 Hz)
  uint32_t now = millis();
  if (now - lastSsePushMs >= 100) {
    lastSsePushMs = now;
    bool anySse = false;
    for (int i = 0; i < MAX_SSE; i++) if (sseClients[i] && sseClients[i].connected()) anySse = true;
    if (anySse) {
      String payload = "data: " + buildStateJson() + "\n\n";
      for (int i = 0; i < MAX_SSE; i++) {
        if (sseClients[i] && sseClients[i].connected()) {
          sseClients[i].print(payload);
        }
      }
    }
  }

  // 3. Record 1 Hz trip & daily speed stats
  tickTripLogger();

  // 4. Auto-sync to Home Assistant when parked (speed == 0) & unsynced data exists (every 45s)
  if (!haSyncInProgress && cfg.mqttHost.length() > 0 && now - lastAutoSyncAttemptMs >= 45000) {
    xSemaphoreTake(stateMutex, portMAX_DELAY);
    double spd = live.speedKmh;
    xSemaphoreGive(stateMutex);
    if (spd < 1.0 && (pendingTripFiles > 0 || lastSyncTime == "--")) {
      lastAutoSyncAttemptMs = now;
      syncToHomeAssistant(false);
    }
  }

  delay(5);
}
