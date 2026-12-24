package com.obddash.m37;

import android.content.Context;
import android.content.SharedPreferences;
import android.util.Log;

import java.io.BufferedReader;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.io.OutputStreamWriter;
import java.io.PrintWriter;
import java.net.InetAddress;
import java.net.ServerSocket;
import java.net.Socket;
import java.net.URLDecoder;
import java.nio.charset.StandardCharsets;
import java.text.SimpleDateFormat;
import java.util.ArrayList;
import java.util.Date;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.TreeMap;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.ConcurrentLinkedQueue;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicLong;

public class ObdEngine {
    private static final String TAG = "M37ObdEngine";
    private static final String PREFS = "m37_obd_prefs";
    private static final String DEFAULT_MAC = "7B:B7:10:07:15:04";

    static class CanFrameState {
        String id;
        int dlc;
        byte[] bytes;
        String hex;
        long count;
        long lastSeenMs;
    }

    static class DtcEntry {
        String ecuId, ecuName, code, statusHex, statusText, desc, source;
        boolean active;
    }

    static class EcuScanResult {
        String txId, rxId, name, rawResponse;
        boolean online;
        int dtcCount;
        List<DtcEntry> dtcs = new ArrayList<>();
    }

    static class DiagJob {
        String kind, arg1, arg2;
        boolean useSession;
        String resultJson;
        final CountDownLatch done = new CountDownLatch(1);
    }

    private static final String[][] M37_ECUS = new String[][] {
        { "7E0", "7E8", "ECM (VQ37VHR Engine)" },
        { "7E1", "7E9", "TCM (7-Speed AT)" },
        { "752", "772", "SRS / Airbag Control" },
        { "740", "760", "ABS / VDC" },
        { "743", "763", "Combination Meter" },
        { "744", "764", "HVAC / Auto Climate" },
        { "745", "765", "BCM (Body Control)" },
        { "747", "767", "EPS / Steering" },
        { "74D", "76D", "IPDM E/R (Relays)" },
        { "710", "730", "I-Key / Steering Lock" },
        { "74F", "76F", "AFS / Memory / Lights" },
        { "754", "774", "Sonar / Parking / AVM" }
    };

    private static final Map<String, String> DTC_DESC = new HashMap<>();
    static {
        DTC_DESC.put("B1018", "Occupant Classification System (Front Passenger Seat Weight Sensor / Under-Seat Connector)");
        DTC_DESC.put("B1017", "Occupant Classification System Communication Circuit");
        DTC_DESC.put("B1019", "Occupant Classification System Zero-Point Calibration Required");
        DTC_DESC.put("B1049", "Driver Airbag Module (Open Circuit / Clockspring)");
        DTC_DESC.put("B1054", "Driver Airbag Module Circuit");
        DTC_DESC.put("B1065", "Passenger Airbag Module Circuit");
        DTC_DESC.put("B1134", "Side Airbag Module (Driver)");
        DTC_DESC.put("B1129", "Side Airbag Module (Passenger)");
        DTC_DESC.put("B1209", "Frontal Crash Zone Sensor");
        DTC_DESC.put("B1210", "Collision Detection / SRS Event Stored");
        DTC_DESC.put("B2631", "Sunload Sensor Circuit (normal at night / dark garage)");
        DTC_DESC.put("B2630", "Sunload Sensor Open/Short Circuit");
        DTC_DESC.put("B2632", "Ambient / Outside Air Temp Sensor Circuit");
        DTC_DESC.put("B2633", "In-Vehicle Cabin Temp Sensor Circuit");
        DTC_DESC.put("B2634", "Intake / Evaporator Temp Sensor Circuit");
        DTC_DESC.put("B2756", "HVAC Mode Door Motor (Driver Side) Actuator / PBR Circuit");
        DTC_DESC.put("B2757", "HVAC Mode Door Motor (Driver Side) Position / PBR Feedback Fault");
        DTC_DESC.put("B2758", "HVAC Mode Door Motor (Driver Side) Circuit / End-Stop Fault");
        DTC_DESC.put("B2562", "Low Battery Voltage Detected by BCM");
        DTC_DESC.put("U1000", "CAN Communication Circuit");
        DTC_DESC.put("U1001", "CAN Communication Bus Off / Line");
        DTC_DESC.put("U0100", "Lost Communication With ECM/PCM");
        DTC_DESC.put("C1109", "ABS Battery Voltage Abnormal");
        DTC_DESC.put("C1143", "Steering Angle Sensor Circuit");
        DTC_DESC.put("P0300", "Random/Multiple Cylinder Misfire Detected");
        DTC_DESC.put("P0420", "Catalyst System Efficiency Below Threshold (Bank 1)");
        DTC_DESC.put("P0430", "Catalyst System Efficiency Below Threshold (Bank 2)");
        DTC_DESC.put("P1078", "Exhaust Valve Timing Control Position Sensor (Bank 1)");
        DTC_DESC.put("P1084", "Exhaust Valve Timing Control Position Sensor (Bank 2)");
    }

    private final Context appCtx;
    private final int httpPort;
    private final long startTimeMs = System.currentTimeMillis();

    private final Object rxLock = new Object();
    private final StringBuilder rxBuf = new StringBuilder();
    private final StringBuilder streamLineBuf = new StringBuilder();
    private volatile boolean liveStreamParse = false;
    private volatile boolean streamHitEnd = false;
    private volatile int streamFramesInBurst = 0;
    private final Set<String> seenInBurst = new HashSet<>();
    private volatile String[] requiredInBurst = null;
    private volatile long lastBroadcastMs = 0;

    private final Object stateLock = new Object();
    private final TreeMap<String, CanFrameState> frames = new TreeMap<>();

    private final Object diagLock = new Object();
    private List<EcuScanResult> lastScanResults = new ArrayList<>();
    private String lastScanTimeStr = "Not scanned yet";
    private int lastTotalDtcs = 0;
    private final ConcurrentLinkedQueue<DiagJob> diagQueue = new ConcurrentLinkedQueue<>();

    private byte last60D0 = 0, last60D1 = 0, last3546 = 0, last4210 = 0;
    private int lastBrakePrs = 0;
    private volatile double latestSpeedKmh = 0;

    private volatile boolean running = false;
    private volatile boolean btConnected = false;
    private volatile boolean reconnectRequested = false;
    private volatile String btStatus = "Waiting for Bluetooth permission...";
    private volatile String deviceName = "KONNWEI";
    private volatile String targetMac;
    private volatile String transportPref; // "auto", "ble", "spp"
    private volatile String activeTransportName = "BLE";
    private volatile String adapterVersion = "ELM327";
    private volatile String protocol = "ISO 15765-4 (CAN 11/500)";
    private volatile String pollMode = "turbo";
    private volatile double batteryVoltage = 0.0;
    private volatile long totalFrames = 0;
    private volatile double framesPerSec = 0.0;
    private volatile double rpmHz = 0.0;
    private volatile double bodyHz = 0.0;
    private volatile long rpmFrameCount = 0;
    private volatile long bodyFrameCount = 0;
    private volatile long cycleCount = 0;
    private final AtomicLong bufferFullCount = new AtomicLong(0);

    private ServerSocket serverSocket;
    private Thread httpThread;
    private Thread btThread;
    private final ExecutorService httpPool = Executors.newCachedThreadPool();
    private final ConcurrentHashMap<Integer, PrintWriter> sseClients = new ConcurrentHashMap<>();
    private final AtomicInteger nextClientId = new AtomicInteger(0);
    private byte[] cachedIndexHtml;

    public ObdEngine(Context ctx, int port) {
        this.appCtx = ctx.getApplicationContext();
        this.httpPort = port;
        SharedPreferences sp = appCtx.getSharedPreferences(PREFS, Context.MODE_PRIVATE);
        this.targetMac = sp.getString("mac", DEFAULT_MAC);
        this.deviceName = sp.getString("name", "KONNWEI");
        this.transportPref = sp.getString("transport", "auto");
        loadIndexHtml();
    }

    private void loadIndexHtml() {
        try (InputStream is = appCtx.getAssets().open("index.html");
             ByteArrayOutputStream bos = new ByteArrayOutputStream()) {
            byte[] buf = new byte[8192];
            int n;
            while ((n = is.read(buf)) > 0) bos.write(buf, 0, n);
            cachedIndexHtml = bos.toByteArray();
        } catch (IOException e) {
            cachedIndexHtml = "<h1>index.html asset missing</h1>".getBytes(StandardCharsets.UTF_8);
        }
    }

    public synchronized void startHttpServer() {
        if (httpThread != null) return;
        running = true;
        httpThread = new Thread(this::httpAcceptLoop, "M37HttpServer");
        httpThread.setDaemon(true);
        httpThread.start();
    }

    public synchronized void startBluetoothLoop() {
        if (btThread != null && btThread.isAlive()) return;
        running = true;
        btThread = new Thread(this::btPollingLoop, "M37BtPoller");
        btThread.setDaemon(true);
        btThread.start();
    }

    public void requestReconnect(String mac, String name, String pref) {
        if (mac != null && !mac.trim().isEmpty()) {
            this.targetMac = mac.trim().toUpperCase(Locale.US);
            if (name != null && !name.trim().isEmpty()) this.deviceName = name.trim();
            if (pref != null && !pref.trim().isEmpty()) this.transportPref = pref.trim().toLowerCase(Locale.US);
            appCtx.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit()
                .putString("mac", targetMac)
                .putString("name", deviceName)
                .putString("transport", transportPref)
                .apply();
        }
        reconnectRequested = true;
        synchronized (rxLock) { rxLock.notifyAll(); }
    }

    public void stop() {
        running = false;
        synchronized (rxLock) { rxLock.notifyAll(); }
        try { if (serverSocket != null) serverSocket.close(); } catch (Throwable ignored) {}
        for (PrintWriter pw : sseClients.values()) {
            try { pw.close(); } catch (Throwable ignored) {}
        }
        sseClients.clear();
    }

    private long uptimeMs() { return System.currentTimeMillis() - startTimeMs; }

    private void onIncomingBytes(byte[] data) {
        String text = new String(data, StandardCharsets.US_ASCII);
        boolean shouldBroadcast = false;
        synchronized (rxLock) {
            rxBuf.append(text);
            if (liveStreamParse) {
                for (int i = 0; i < text.length(); i++) {
                    char c = text.charAt(i);
                    if (c == '\r' || c == '\n') {
                        if (streamLineBuf.length() > 0) {
                            String ln = streamLineBuf.toString();
                            streamLineBuf.setLength(0);
                            if (ln.contains("BUFFER FULL")) {
                                bufferFullCount.incrementAndGet();
                                streamHitEnd = true;
                            } else if (ln.contains("STOPPED") || ln.contains(">")) {
                                streamHitEnd = true;
                            } else {
                                boolean[] urgent = new boolean[1];
                                String parsedId = parseSingleLine(ln, urgent);
                                if (parsedId != null) {
                                    streamFramesInBurst++;
                                    seenInBurst.add(parsedId);
                                    String[] req = requiredInBurst;
                                    if (req != null) {
                                        boolean all = true;
                                        for (String r : req) {
                                            if (!seenInBurst.contains(r)) { all = false; break; }
                                        }
                                        if (all) streamHitEnd = true;
                                    }
                                    long now = uptimeMs();
                                    if (urgent[0] || (now - lastBroadcastMs >= 25)) {
                                        lastBroadcastMs = now;
                                        shouldBroadcast = true;
                                    }
                                }
                            }
                        }
                    } else if (c == '>') {
                        streamHitEnd = true;
                    } else {
                        streamLineBuf.append(c);
                    }
                }
            }
            rxLock.notifyAll();
        }
        if (shouldBroadcast) {
            httpPool.execute(this::broadcastState);
        }
    }

    private String sendCmd(BtTransport tr, String cmd, int timeoutMs) throws IOException {
        synchronized (rxLock) {
            liveStreamParse = false;
            requiredInBurst = null;
            rxBuf.setLength(0);
        }
        tr.write((cmd + "\r").getBytes(StandardCharsets.US_ASCII));
        long deadline = System.currentTimeMillis() + timeoutMs;
        synchronized (rxLock) {
            while (running && !reconnectRequested && tr.isConnected()) {
                if (rxBuf.indexOf(">") >= 0) return rxBuf.toString();
                long rem = deadline - System.currentTimeMillis();
                if (rem <= 0) break;
                try { rxLock.wait(Math.min(rem, 15)); } catch (InterruptedException ignored) { break; }
            }
            return rxBuf.toString();
        }
    }

    private int streamBurst(BtTransport tr, int maxWaitMs, String[] reqIds) throws IOException {
        synchronized (rxLock) {
            rxBuf.setLength(0);
            streamLineBuf.setLength(0);
            seenInBurst.clear();
            requiredInBurst = reqIds;
            streamHitEnd = false;
            streamFramesInBurst = 0;
            liveStreamParse = true;
        }
        tr.write("ATMA\r".getBytes(StandardCharsets.US_ASCII));
        long deadline = System.currentTimeMillis() + maxWaitMs;
        synchronized (rxLock) {
            while (running && !reconnectRequested && tr.isConnected() && !streamHitEnd) {
                long rem = deadline - System.currentTimeMillis();
                if (rem <= 0) break;
                try { rxLock.wait(Math.min(rem, 10)); } catch (InterruptedException ignored) { break; }
            }
            liveStreamParse = false;
            requiredInBurst = null;
            boolean alreadyPrompt = rxBuf.indexOf(">") >= 0;
            int got = streamFramesInBurst;
            if (!alreadyPrompt && tr.isConnected()) {
                // release lock before sendCmd
            } else {
                return got;
            }
        }
        sendCmd(tr, "", 220);
        return streamFramesInBurst;
    }

    private static int hexVal(char c) {
        if (c >= '0' && c <= '9') return c - '0';
        if (c >= 'A' && c <= 'F') return c - 'A' + 10;
        if (c >= 'a' && c <= 'f') return c - 'a' + 10;
        return -1;
    }

    private String parseSingleLine(String rawLine, boolean[] urgentOut) {
        if (rawLine == null) return null;
        String t = rawLine.trim();
        if (t.length() < 5) return null;
        if (t.contains("STOPPED") || t.contains("BUFFER") || t.contains("ERROR") || t.contains("NO DATA") || t.contains("OK")) return null;

        String id;
        byte[] data;
        int dlc;

        if (t.indexOf(' ') < 0) {
            if (t.length() < 5 || t.length() > 19 || ((t.length() - 3) % 2 != 0)) return null;
            if (hexVal(t.charAt(0)) < 0 || hexVal(t.charAt(1)) < 0 || hexVal(t.charAt(2)) < 0) return null;
            id = t.substring(0, 3).toUpperCase(Locale.US);
            dlc = (t.length() - 3) / 2;
            data = new byte[dlc];
            for (int i = 0; i < dlc; i++) {
                int hi = hexVal(t.charAt(3 + i * 2));
                int lo = hexVal(t.charAt(4 + i * 2));
                if (hi < 0 || lo < 0) return null;
                data[i] = (byte) ((hi << 4) | lo);
            }
        } else {
            String[] parts = t.split("\\s+");
            if (parts.length < 2 || parts[0].length() != 3) return null;
            id = parts[0].toUpperCase(Locale.US);
            int start = 1;
            if (parts.length >= 3 && parts[1].length() == 1) {
                try {
                    dlc = Integer.parseInt(parts[1]);
                    if (dlc >= 0 && dlc <= 8 && parts.length >= 2 + dlc) start = 2;
                    else dlc = parts.length - 1;
                } catch (NumberFormatException e) { dlc = parts.length - 1; }
            } else {
                dlc = parts.length - 1;
            }
            if (dlc < 0 || dlc > 8 || parts.length < start + dlc) return null;
            data = new byte[dlc];
            for (int i = 0; i < dlc; i++) {
                if (parts[start + i].length() != 2) return null;
                try { data[i] = (byte) Integer.parseInt(parts[start + i], 16); }
                catch (NumberFormatException e) { return null; }
            }
        }

        StringBuilder hexSb = new StringBuilder(dlc * 3);
        for (int i = 0; i < dlc; i++) {
            if (i > 0) hexSb.append(' ');
            hexSb.append(String.format(Locale.US, "%02X", data[i] & 0xFF));
        }

        long nowMs = uptimeMs();
        synchronized (stateLock) {
            CanFrameState st = frames.get(id);
            if (st == null) {
                st = new CanFrameState();
                st.id = id;
                frames.put(id, st);
            }
            st.dlc = dlc;
            st.bytes = data;
            st.hex = hexSb.toString();
            st.count++;
            st.lastSeenMs = nowMs;
            totalFrames++;

            if ("180".equals(id)) {
                rpmFrameCount++;
            } else if ("60D".equals(id) && dlc >= 2) {
                bodyFrameCount++;
                if (data[0] != last60D0 || data[1] != last60D1) {
                    last60D0 = data[0];
                    last60D1 = data[1];
                    urgentOut[0] = true;
                }
            } else if ("354".equals(id) && dlc >= 7) {
                latestSpeedKmh = (((data[0] & 0xFF) << 8) | (data[1] & 0xFF)) * 0.01;
                if (data[6] != last3546) {
                    last3546 = data[6];
                    urgentOut[0] = true;
                }
            } else if ("292".equals(id) && dlc >= 7) {
                int prs = data[6] & 0xFF;
                if (Math.abs(prs - lastBrakePrs) >= 2) {
                    lastBrakePrs = prs;
                    urgentOut[0] = true;
                }
            } else if ("421".equals(id) && dlc >= 1) {
                if (data[0] != last4210) {
                    last4210 = data[0];
                    urgentOut[0] = true;
                }
            }
        }
        return id;
    }

    private BtTransport openTransport() throws IOException {
        BtTransport.DataListener dl = new BtTransport.DataListener() {
            @Override public void onData(byte[] bytes) { onIncomingBytes(bytes); }
            @Override public void onDisconnected(String reason) {
                btConnected = false;
                btStatus = "Disconnected (" + reason + ")";
                synchronized (rxLock) { rxLock.notifyAll(); }
                broadcastState();
            }
        };

        if ("spp".equals(transportPref)) {
            btStatus = "Connecting Classic SPP to " + targetMac + "...";
            broadcastState();
            return new BtTransport.ClassicSppTransport(appCtx, targetMac, dl);
        }
        if ("ble".equals(transportPref)) {
            btStatus = "Connecting BLE GATT to " + targetMac + "...";
            broadcastState();
            return new BtTransport.BleGattTransport(appCtx, targetMac, dl);
        }
        // Auto mode: Try BLE GATT first (KONNWEI FFF0), fallback to Classic SPP!
        try {
            btStatus = "Connecting BLE to " + targetMac + "...";
            broadcastState();
            return new BtTransport.BleGattTransport(appCtx, targetMac, dl);
        } catch (IOException bleErr) {
            Log.w(TAG, "BLE failed (" + bleErr.getMessage() + "), trying Classic SPP fallback...");
            btStatus = "BLE failed, trying Classic SPP...";
            broadcastState();
            return new BtTransport.ClassicSppTransport(appCtx, targetMac, dl);
        }
    }

    private void setMaskFilter(BtTransport tr, String mask, String flt, String[] cur) throws IOException {
        if (!mask.equals(cur[0])) { sendCmd(tr, "ATCM " + mask, 250); cur[0] = mask; }
        if (!flt.equals(cur[1])) { sendCmd(tr, "ATCF " + flt, 250); cur[1] = flt; }
    }

    private void readVoltage(BtTransport tr) throws IOException {
        String r = sendCmd(tr, "ATRV", 450);
        int vIdx = r.indexOf('V');
        if (vIdx > 0) {
            StringBuilder num = new StringBuilder();
            for (int i = vIdx - 1; i >= 0; i--) {
                char c = r.charAt(i);
                if ((c >= '0' && c <= '9') || c == '.') num.insert(0, c);
                else if (num.length() > 0) break;
            }
            try {
                double v = Double.parseDouble(num.toString());
                if (v > 5 && v < 20) batteryVoltage = v;
            } catch (NumberFormatException ignored) {}
        }
    }

    private void btPollingLoop() {
        String[] extraExact = new String[] { "1F9", "174", "176", "177", "160", "182", "280", "2DE" };
        int extraIdx = 0;
        String[] reqSteerBrake = new String[] { "002", "292" };
        String[] reqGearBody = new String[] { "421", "60D" };
        String[] reqBrake = new String[] { "292" };

        while (running) {
            reconnectRequested = false;
            BtTransport tr = null;
            try {
                btConnected = false;
                tr = openTransport();
                activeTransportName = tr.getTransportName();
                btStatus = "Initializing ELM327 (" + activeTransportName + ")...";
                broadcastState();

                String z = sendCmd(tr, "ATZ", 4000);
                if (z.contains("ELM327")) {
                    int idx = z.indexOf("ELM327");
                    int end = z.indexOf('\r', idx);
                    adapterVersion = (end > idx) ? z.substring(idx, end).trim() : "ELM327 v1.5";
                }
                sendCmd(tr, "ATE0", 800);
                sendCmd(tr, "ATL0", 800);
                sendCmd(tr, "ATS0", 800);
                sendCmd(tr, "ATD0", 800);
                sendCmd(tr, "ATH1", 800);
                sendCmd(tr, "ATCAF0", 800);
                sendCmd(tr, "ATSP6", 800);
                readVoltage(tr);

                btConnected = true;
                btStatus = "Live CAN (" + activeTransportName + ")";

                String[] cur = new String[] { "", "" };
                for (String sl : new String[] { "000", "200", "300", "380", "400", "500", "580", "600", "680" }) {
                    setMaskFilter(tr, "780", sl, cur);
                    streamBurst(tr, ("500".equals(sl) || "580".equals(sl)) ? 230 : 120, null);
                }
                setMaskFilter(tr, "4FA", "080", cur);
                streamBurst(tr, 120, null);
                setMaskFilter(tr, "7FF", "292", cur);
                streamBurst(tr, 60, reqBrake);
                broadcastState();

                long rateStart = System.currentTimeMillis();
                long slowStart = System.currentTimeMillis();
                long baseFrames = totalFrames, baseRpm = rpmFrameCount, baseBody = bodyFrameCount;
                int slowPhase = 0;

                while (running && !reconnectRequested && tr.isConnected()) {
                    DiagJob job;
                    while ((job = diagQueue.poll()) != null) {
                        try {
                            btStatus = "scan".equals(job.kind) ? "Scanning 12 ECUs..."
                                     : "clear".equals(job.kind) ? "Clearing Fault Codes..."
                                     : "Executing OBD Command...";
                            broadcastState();
                            if ("scan".equals(job.kind)) job.resultJson = runFullDtcScan(tr);
                            else if ("clear".equals(job.kind)) job.resultJson = runClearDtcs(tr, job.arg1);
                            else if ("action".equals(job.kind)) job.resultJson = runObdAction(tr, job.arg1);
                            else if ("raw".equals(job.kind)) job.resultJson = runRawDiagCmd(tr, job.arg1, job.arg2, job.useSession);
                            else job.resultJson = "{\"ok\":false,\"message\":\"Unknown job\"}";
                        } catch (Exception jex) {
                            job.resultJson = "{\"ok\":false,\"message\":\"" + jsonEsc(jex.getMessage()) + "\"}";
                            try { restoreStreamMode(tr); } catch (Throwable ignored) {}
                        } finally {
                            cur[0] = ""; cur[1] = "";
                            btStatus = "Live CAN (" + activeTransportName + ")";
                            job.done.countDown();
                            broadcastState();
                        }
                    }

                    cycleCount++;
                    String mode = pollMode;
                    if ("turbo".equals(mode)) {
                        setMaskFilter(tr, "52B", "100", cur);
                        streamBurst(tr, 250, null);
                        setMaskFilter(tr, "56F", "002", cur);
                        streamBurst(tr, 110, reqSteerBrake);
                        setMaskFilter(tr, "5D3", "401", cur);
                        streamBurst(tr, 165, reqGearBody);

                        if (System.currentTimeMillis() - slowStart >= 2200) {
                            slowStart = System.currentTimeMillis();
                            if (slowPhase == 0) {
                                readVoltage(tr);
                                setMaskFilter(tr, "762", "540", cur);
                                streamBurst(tr, 210, null);
                            } else if (slowPhase == 1) {
                                setMaskFilter(tr, "4FA", "080", cur);
                                streamBurst(tr, 110, null);
                            } else {
                                readVoltage(tr);
                                setMaskFilter(tr, "780", "500", cur);
                                streamBurst(tr, 190, null);
                            }
                            slowPhase = (slowPhase + 1) % 3;
                        }
                    } else if ("balanced".equals(mode)) {
                        setMaskFilter(tr, "52B", "100", cur);
                        streamBurst(tr, 200, null);
                        setMaskFilter(tr, "56F", "002", cur);
                        streamBurst(tr, 110, reqSteerBrake);
                        setMaskFilter(tr, "5D3", "401", cur);
                        streamBurst(tr, 165, reqGearBody);
                        setMaskFilter(tr, "4FA", "080", cur);
                        streamBurst(tr, 110, null);
                        if (System.currentTimeMillis() - slowStart >= 1600) {
                            slowStart = System.currentTimeMillis();
                            readVoltage(tr);
                            setMaskFilter(tr, "780", (slowPhase == 0) ? "580" : "500", cur);
                            streamBurst(tr, 190, null);
                            slowPhase = (slowPhase + 1) % 2;
                        }
                    } else {
                        setMaskFilter(tr, "52B", "100", cur);
                        streamBurst(tr, 150, null);
                        setMaskFilter(tr, "5D3", "401", cur);
                        streamBurst(tr, 155, reqGearBody);
                        String[] allSlices = new String[] { "000", "200", "300", "380", "400", "500", "580", "600", "680" };
                        setMaskFilter(tr, "780", allSlices[(int) (cycleCount % allSlices.length)], cur);
                        streamBurst(tr, 140, null);
                        String ex = extraExact[extraIdx];
                        extraIdx = (extraIdx + 1) % extraExact.length;
                        setMaskFilter(tr, "7FF", ex, cur);
                        streamBurst(tr, 80, new String[] { ex });
                        if (System.currentTimeMillis() - slowStart >= 2000) {
                            slowStart = System.currentTimeMillis();
                            readVoltage(tr);
                        }
                    }

                    long now = System.currentTimeMillis();
                    if (now - rateStart >= 1000) {
                        double secs = (now - rateStart) / 1000.0;
                        framesPerSec = (totalFrames - baseFrames) / secs;
                        rpmHz = (rpmFrameCount - baseRpm) / secs;
                        bodyHz = (bodyFrameCount - baseBody) / secs;
                        baseFrames = totalFrames;
                        baseRpm = rpmFrameCount;
                        baseBody = bodyFrameCount;
                        rateStart = now;
                    }
                    broadcastState();
                }
            } catch (Throwable ex) {
                btConnected = false;
                btStatus = "Reconnecting (" + ex.getMessage() + ")";
                Log.w(TAG, btStatus);
                broadcastState();
            } finally {
                liveStreamParse = false;
                if (tr != null) tr.close();
            }
            if (running && !reconnectRequested) {
                try { Thread.sleep(2500); } catch (InterruptedException ignored) {}
            }
        }
    }

    // --- Diagnostics & Active Tests ---
    private void enterDiagMode(BtTransport tr) throws IOException {
        sendCmd(tr, "ATAR", 400);
        sendCmd(tr, "ATCRA", 400);
        sendCmd(tr, "ATS1", 400);
        sendCmd(tr, "ATH1", 400);
        sendCmd(tr, "ATCAF1", 400);
        sendCmd(tr, "ATAL", 400);
        sendCmd(tr, "ATST32", 400);
    }

    private void restoreStreamMode(BtTransport tr) throws IOException {
        sendCmd(tr, "ATFCSM 0", 400);
        sendCmd(tr, "ATCRA", 400);
        sendCmd(tr, "ATS0", 400);
        sendCmd(tr, "ATD0", 400);
        sendCmd(tr, "ATH1", 400);
        sendCmd(tr, "ATCAF0", 400);
    }

    private void setupEcuAddressing(BtTransport tr, String txId, String rxId) throws IOException {
        sendCmd(tr, "ATSH " + txId, 350);
        sendCmd(tr, (rxId != null && !rxId.isEmpty()) ? ("ATCRA " + rxId) : "ATCRA", 350);
        sendCmd(tr, "ATFCSH " + txId, 350);
        sendCmd(tr, "ATFCSD 300000", 350);
        sendCmd(tr, "ATFCSM 1", 350);
    }

    private static List<Byte> extractIsoTpPayload(String raw, String expectedRxId) {
        List<Byte> res = new ArrayList<>();
        if (raw == null || raw.isEmpty()) return res;
        int expectedLen = -1;
        for (String line : raw.split("[\\r\\n]+")) {
            String t = line.trim();
            if (t.length() < 4 || ">".equals(t) || t.contains("NO DATA") || t.contains("ERROR") || t.contains("STOPPED") || t.contains("SEARCHING")) continue;
            String[] parts = t.split("\\s+");
            if (parts.length < 2) continue;
            int idx = 0;
            if (parts[0].length() == 3) {
                if (expectedRxId != null && !expectedRxId.isEmpty() && !parts[0].equalsIgnoreCase(expectedRxId)) continue;
                idx = 1;
            }
            List<Byte> frame = new ArrayList<>();
            for (int i = idx; i < parts.length; i++) {
                if (parts[i].length() == 2) {
                    try { frame.add((byte) Integer.parseInt(parts[i], 16)); } catch (NumberFormatException ignored) {}
                }
            }
            if (frame.size() < 2) continue;
            int pci = frame.get(0) & 0xFF;
            int ft = (pci >> 4) & 0x0F;
            if (ft == 0) {
                int len = pci & 0x0F;
                for (int i = 1; i < frame.size() && i <= len; i++) res.add(frame.get(i));
                return res;
            } else if (ft == 1 && frame.size() >= 3) {
                expectedLen = ((pci & 0x0F) << 8) | (frame.get(1) & 0xFF);
                for (int i = 2; i < frame.size(); i++) res.add(frame.get(i));
            } else if (ft == 2) {
                for (int i = 1; i < frame.size(); i++) {
                    if (expectedLen < 0 || res.size() < expectedLen) res.add(frame.get(i));
                }
            }
        }
        return res;
    }

    private static String decodeDtcCode(byte b1, byte b2) {
        char[] prefix = new char[] { 'P', 'C', 'B', 'U' };
        int u1 = b1 & 0xFF, u2 = b2 & 0xFF;
        return String.format(Locale.US, "%c%X%X%X%X", prefix[(u1 >> 6) & 3], (u1 >> 4) & 3, u1 & 15, (u2 >> 4) & 15, u2 & 15);
    }

    private static String lookupDtcDesc(String code) {
        String d = DTC_DESC.get(code.toUpperCase(Locale.US));
        if (d != null) return d;
        if (code.startsWith("B26") || code.startsWith("B27")) return "Infiniti HVAC / Body Sensor Circuit (" + code + ")";
        if (code.startsWith("B1")) return "Infiniti SRS / Airbag System Fault (" + code + ")";
        if (code.startsWith("B")) return "Body / Comfort System Fault (" + code + ")";
        if (code.startsWith("C")) return "Chassis / ABS / VDC / TPMS Fault (" + code + ")";
        if (code.startsWith("U")) return "CAN Network Communication Fault (" + code + ")";
        return "Diagnostic Trouble Code (" + code + ")";
    }

    private static String joinList(List<String> items, String sep) {
        StringBuilder sb = new StringBuilder();
        for (int i = 0; i < items.size(); i++) {
            if (i > 0) sb.append(sep);
            sb.append(items.get(i));
        }
        return sb.toString();
    }

    private static String cleanRaw(String s) {
        return (s == null) ? "" : s.replace("\r", " | ").replace("\n", "").replace(">", "").trim();
    }

    private String runFullDtcScan(BtTransport tr) throws IOException {
        enterDiagMode(tr);
        List<EcuScanResult> results = new ArrayList<>();
        int totalDtcs = 0;
        try {
            for (String[] e : M37_ECUS) {
                String txId = e[0], rxId = e[1], name = e[2];
                EcuScanResult er = new EcuScanResult();
                er.txId = txId; er.rxId = rxId; er.name = name;
                setupEcuAddressing(tr, txId, rxId);
                Set<String> seen = new HashSet<>();

                if ("7E0".equals(txId)) {
                    for (String[] m : new String[][] { { "03", "OBD Stored" }, { "0A", "OBD Permanent" } }) {
                        String rObd = sendCmd(tr, m[0], 1100);
                        if (!rObd.contains("NO DATA")) {
                            er.online = true;
                            List<Byte> bytes = extractIsoTpPayload(rObd, rxId);
                            if (bytes.size() >= 4 && ((bytes.get(0) & 0xFF) == 0x43 || (bytes.get(0) & 0xFF) == 0x4A)) {
                                int cnt = bytes.get(1) & 0xFF;
                                for (int i = 2; i + 1 < bytes.size() && (i - 2) / 2 < cnt; i += 2) {
                                    if (bytes.get(i) == 0 && bytes.get(i + 1) == 0) continue;
                                    String code = decodeDtcCode(bytes.get(i), bytes.get(i + 1));
                                    if (seen.add(code)) {
                                        DtcEntry de = new DtcEntry();
                                        de.ecuId = txId; de.ecuName = name; de.code = code;
                                        de.statusHex = "OBD"; de.statusText = m[1]; de.active = true;
                                        de.desc = lookupDtcDesc(code); de.source = m[1];
                                        er.dtcs.add(de);
                                    }
                                }
                            }
                        }
                    }
                }

                String r19 = sendCmd(tr, "1902FF", 1300);
                List<Byte> payload = extractIsoTpPayload(r19, rxId);
                if (payload.isEmpty() || (payload.size() >= 3 && (payload.get(0) & 0xFF) == 0x7F)) {
                    String sRes = sendCmd(tr, "10C0", 700);
                    if (!sRes.contains("NO DATA")) er.online = true;
                    r19 = sendCmd(tr, "1902FF", 1400);
                    payload = extractIsoTpPayload(r19, rxId);
                    sendCmd(tr, "1081", 350);
                } else {
                    er.online = true;
                }
                er.rawResponse = cleanRaw(r19);

                if (payload.size() >= 3 && (payload.get(0) & 0xFF) == 0x59 && (payload.get(1) & 0xFF) == 0x02) {
                    er.online = true;
                    for (int i = 3; i + 3 < payload.size(); i += 4) {
                        byte b1 = payload.get(i), b2 = payload.get(i + 1), b3 = payload.get(i + 2), st = payload.get(i + 3);
                        if (b1 == 0 && b2 == 0) continue;
                        String code = decodeDtcCode(b1, b2);
                        if (b3 != 0) code += String.format(Locale.US, "-%02X", b3 & 0xFF);
                        int stU = st & 0xFF;
                        boolean act = ((stU & 0x01) != 0) || ((stU & 0x08) != 0);
                        List<String> fl = new ArrayList<>();
                        if ((stU & 0x01) != 0) fl.add("CURRENT");
                        if ((stU & 0x08) != 0) fl.add("CONFIRMED");
                        if ((stU & 0x04) != 0) fl.add("PENDING");
                        if ((stU & 0x80) != 0) fl.add("MIL");
                        if (fl.isEmpty()) fl.add("PAST/STORED");
                        if (seen.add(code)) {
                            DtcEntry de = new DtcEntry();
                            de.ecuId = txId; de.ecuName = name; de.code = code;
                            de.statusHex = String.format(Locale.US, "0x%02X", stU);
                            de.statusText = joinList(fl, " · ");
                            de.active = act;
                            de.desc = lookupDtcDesc(code.split("-")[0]);
                            de.source = "UDS 19 02";
                            er.dtcs.add(de);
                        }
                    }
                } else if (!er.online && !r19.contains("NO DATA")) {
                    er.online = true;
                }
                er.dtcCount = er.dtcs.size();
                totalDtcs += er.dtcCount;
                results.add(er);
            }
        } finally {
            restoreStreamMode(tr);
        }
        synchronized (diagLock) {
            lastScanResults = results;
            lastTotalDtcs = totalDtcs;
            lastScanTimeStr = new SimpleDateFormat("HH:mm:ss", Locale.US).format(new Date());
        }
        return buildDiagJson();
    }

    private String runClearDtcs(BtTransport tr, String targetTxId) throws IOException {
        if (latestSpeedKmh > 1.0) {
            return "{\"ok\":false,\"message\":\"Safety interlock: Vehicle must be stationary (0 km/h) to clear DTCs.\"}";
        }
        enterDiagMode(tr);
        List<String> logs = new ArrayList<>();
        try {
            if (targetTxId == null || targetTxId.isEmpty() || "ALL".equalsIgnoreCase(targetTxId)) {
                setupEcuAddressing(tr, "7DF", "");
                logs.add("OBD 04 => " + cleanRaw(sendCmd(tr, "04", 1200)));
                for (String[] e : M37_ECUS) {
                    setupEcuAddressing(tr, e[0], e[1]);
                    sendCmd(tr, "10C0", 500);
                    logs.add(e[0] + " => " + cleanRaw(sendCmd(tr, "14FFFFFF", 1000)));
                    sendCmd(tr, "1081", 300);
                }
            } else {
                String rxId = "";
                for (String[] e : M37_ECUS) if (e[0].equalsIgnoreCase(targetTxId)) rxId = e[1];
                setupEcuAddressing(tr, targetTxId.toUpperCase(Locale.US), rxId);
                if ("7E0".equalsIgnoreCase(targetTxId)) logs.add("7E0 04 => " + cleanRaw(sendCmd(tr, "04", 1000)));
                sendCmd(tr, "10C0", 500);
                logs.add(targetTxId + " => " + cleanRaw(sendCmd(tr, "14FFFFFF", 1000)));
                sendCmd(tr, "1081", 300);
            }
        } finally {
            restoreStreamMode(tr);
        }
        runFullDtcScan(tr);
        return "{\"ok\":true,\"message\":\"Clear sequence sent & re-scanned.\",\"log\":\"" + jsonEsc(joinList(logs, " ; ")) + "\",\"diag\":" + buildDiagJson() + "}";
    }

    private String runObdAction(BtTransport tr, String actionName) throws IOException {
        if (latestSpeedKmh > 1.0) {
            return "{\"ok\":false,\"action\":\"" + jsonEsc(actionName) + "\",\"message\":\"Safety interlock: Car must be parked (0 km/h).\"}";
        }
        String txId = "745", rxId = "765", lid = "3B", valOn = "02", label = actionName;
        int pulseMs = 1500;
        switch (actionName == null ? "" : actionName) {
            case "flash_highbeams": txId="745"; rxId="765"; lid="3B"; valOn="02"; pulseMs=1600; label="Flash High Beams (BCM 0x3B)"; break;
            case "flash_lowbeams":  txId="745"; rxId="765"; lid="3B"; valOn="01"; pulseMs=1600; label="Flash Xenon Low Beams (BCM 0x3B)"; break;
            case "flash_fogs":      txId="745"; rxId="765"; lid="3D"; valOn="01"; pulseMs=1600; label="Flash Front Fog Lamps (BCM 0x3D)"; break;
            case "flash_tail":      txId="745"; rxId="765"; lid="3A"; valOn="01"; pulseMs=1600; label="Flash Tail / Parking Lamps (BCM 0x3A)"; break;
            case "turn_left":       txId="745"; rxId="765"; lid="2F"; valOn="02"; pulseMs=2200; label="Left Turn Signal Blink (BCM 0x2F)"; break;
            case "turn_right":      txId="745"; rxId="765"; lid="2F"; valOn="01"; pulseMs=2200; label="Right Turn Signal Blink (BCM 0x2F)"; break;
            case "wipers_lo":       txId="745"; rxId="765"; lid="45"; valOn="02"; pulseMs=1000; label="Front Wipers LO (BCM 0x45)"; break;
            case "wipers_hi":       txId="745"; rxId="765"; lid="45"; valOn="01"; pulseMs=1000; label="Front Wipers HI (BCM 0x45)"; break;
            case "dash_chime":      txId="745"; rxId="765"; lid="10"; valOn="01"; pulseMs=1200; label="Dashboard Warning Chime (BCM 0x10)"; break;
            case "lock_doors":      txId="745"; rxId="765"; lid="1C"; valOn="01"; pulseMs=600;  label="Door Lock (BCM 0x1C v01)"; break;
            case "unlock_doors":    txId="745"; rxId="765"; lid="1C"; valOn="02"; pulseMs=600;  label="Door Unlock (BCM 0x1C v02)"; break;
            case "ipdm_defogger":   txId="74D"; rxId="76D"; lid="0A"; valOn="01"; pulseMs=1800; label="Rear Window Defogger (IPDM 0x0A)"; break;
            case "ipdm_fan":        txId="74D"; rxId="76D"; lid="09"; valOn="02"; pulseMs=2000; label="Radiator Cooling Fan MID (IPDM 0x09)"; break;
            case "ipdm_wipers":     txId="74D"; rxId="76D"; lid="08"; valOn="01"; pulseMs=900;  label="IPDM Front Wipers (0x08)"; break;
            default: return "{\"ok\":false,\"message\":\"Unknown action\"}";
        }

        enterDiagMode(tr);
        String ses = "", act = "", off = "";
        boolean ok = false;
        try {
            setupEcuAddressing(tr, txId, rxId);
            ses = cleanRaw(sendCmd(tr, "10C0", 700));
            act = cleanRaw(sendCmd(tr, "30" + lid + "20" + valOn, 900));
            ok = act.contains(" 70 " + lid) || act.contains(" 70 ");
            if (ok && pulseMs > 0) {
                try { Thread.sleep(pulseMs); } catch (InterruptedException ignored) {}
                off = cleanRaw(sendCmd(tr, "30" + lid + "2000", 700));
            }
            sendCmd(tr, "1081", 350);
        } finally {
            restoreStreamMode(tr);
        }
        String msg = ok ? (label + " EXECUTED! (ECU " + rxId + " replied 70 " + lid + ")")
                        : (label + " rejected by ECU " + rxId + ": " + act);
        return "{\"ok\":" + ok + ",\"action\":\"" + jsonEsc(actionName) + "\",\"message\":\"" + jsonEsc(msg) +
               "\",\"session\":\"" + jsonEsc(ses) + "\",\"response\":\"" + jsonEsc(act) + "\",\"offResponse\":\"" + jsonEsc(off) + "\"}";
    }

    private String runRawDiagCmd(BtTransport tr, String txId, String hexCmd, boolean useSession) throws IOException {
        if (txId == null || txId.trim().isEmpty()) txId = "7E0";
        txId = txId.trim().toUpperCase(Locale.US);
        hexCmd = (hexCmd == null ? "" : hexCmd).replace(" ", "").trim().toUpperCase(Locale.US);
        if (hexCmd.length() < 2) return "{\"ok\":false,\"message\":\"Empty command\"}";
        String rxId = "";
        for (String[] e : M37_ECUS) if (e[0].equals(txId)) rxId = e[1];
        enterDiagMode(tr);
        String ses = "", raw = "";
        try {
            setupEcuAddressing(tr, txId, rxId);
            if (useSession) ses = cleanRaw(sendCmd(tr, "10C0", 700));
            raw = cleanRaw(sendCmd(tr, hexCmd, 1500));
            if (useSession) sendCmd(tr, "1081", 350);
        } finally {
            restoreStreamMode(tr);
        }
        return "{\"ok\":true,\"txId\":\"" + jsonEsc(txId) + "\",\"rxId\":\"" + jsonEsc(rxId) +
               "\",\"cmd\":\"" + jsonEsc(hexCmd) + "\",\"session\":\"" + jsonEsc(ses) + "\",\"response\":\"" + jsonEsc(raw) + "\"}";
    }

    // --- JSON Builders ---
    private static String jsonEsc(String s) {
        if (s == null) return "";
        return s.replace("\\", "\\\\").replace("\"", "\\\"").replace("\r", "").replace("\n", " ");
    }

    private static String fmt(double v, int d) {
        return String.format(Locale.US, "%." + d + "f", v);
    }

    private byte[] getBytes(String id) {
        CanFrameState st = frames.get(id);
        return (st != null) ? st.bytes : null;
    }

    private static String decodeGear(int b0) {
        switch (b0) {
            case 0x08: return "P"; case 0x10: return "R"; case 0x18: return "N";
            case 0x20: return "D"; case 0x28: return "DS"; case 0x30: return "S";
            case 0x80: return "M1"; case 0x88: return "M2"; case 0x90: return "M3";
            case 0x98: return "M4"; case 0xA0: return "M5"; case 0xA8: return "M6"; case 0xB0: return "M7";
            default:
                int top = b0 & 0xF8;
                if (top == 0x08) return "P"; if (top == 0x10) return "R";
                if (top == 0x18) return "N"; if (top == 0x20) return "D"; if (top == 0x28) return "DS";
                return String.format(Locale.US, "0x%02X", b0);
        }
    }

    private String buildDiagJson() {
        synchronized (diagLock) {
            StringBuilder sb = new StringBuilder(2048);
            sb.append("{\"scannedAt\":\"").append(jsonEsc(lastScanTimeStr)).append("\",\"totalDtcs\":").append(lastTotalDtcs).append(",\"ecus\":[");
            for (int i = 0; i < lastScanResults.size(); i++) {
                EcuScanResult e = lastScanResults.get(i);
                if (i > 0) sb.append(",");
                sb.append("{\"txId\":\"").append(e.txId).append("\",\"rxId\":\"").append(e.rxId).append("\",\"name\":\"")
                  .append(jsonEsc(e.name)).append("\",\"online\":").append(e.online).append(",\"dtcCount\":").append(e.dtcCount)
                  .append(",\"raw\":\"").append(jsonEsc(e.rawResponse)).append("\",\"dtcs\":[");
                for (int j = 0; j < e.dtcs.size(); j++) {
                    DtcEntry d = e.dtcs.get(j);
                    if (j > 0) sb.append(",");
                    sb.append("{\"code\":\"").append(jsonEsc(d.code)).append("\",\"statusHex\":\"").append(jsonEsc(d.statusHex))
                      .append("\",\"status\":\"").append(jsonEsc(d.statusText)).append("\",\"active\":").append(d.active)
                      .append(",\"desc\":\"").append(jsonEsc(d.desc)).append("\",\"source\":\"").append(jsonEsc(d.source)).append("\"}");
                }
                sb.append("]}");
            }
            sb.append("]}");
            return sb.toString();
        }
    }

    private String buildStateJson() {
        synchronized (stateLock) {
            long nowMs = uptimeMs();
            double rpm = 0, throttlePct = 0, engineLoadRaw = 0;
            byte[] b180 = getBytes("180"), b1F9 = getBytes("1F9");
            if (b180 != null && b180.length >= 6) {
                rpm = ((((b180[0] & 0xFF) << 8) | (b180[1] & 0xFF)) & 0x7FFF) * 0.125;
                engineLoadRaw = b180[4] & 0xFF;
                throttlePct = Math.round(((b180[5] & 0xFF) / 255.0) * 1000.0) / 10.0;
            } else if (b1F9 != null && b1F9.length >= 4) {
                rpm = ((((b1F9[2] & 0xFF) << 8) | (b1F9[3] & 0xFF)) & 0x7FFF) * 0.125;
            }
            boolean engineRunning = rpm > 200;
            boolean acOn = false;
            if (b1F9 != null && b1F9.length >= 1) {
                if ((b1F9[0] & 0x20) != 0) engineRunning = true;
                acOn = (b1F9[0] & 0x40) != 0;
            }

            double speedKmh = 0;
            boolean brakePedal = false, tcsOff = false;
            byte[] b354 = getBytes("354");
            if (b354 != null && b354.length >= 7) {
                speedKmh = (((b354[0] & 0xFF) << 8) | (b354[1] & 0xFF)) * 0.01;
                brakePedal = ((b354[6] & 0x30) != 0);
                tcsOff = (b354[4] & 0x40) != 0;
            }
            double speedClusterKmh = speedKmh, speedClusterMph = speedKmh * 0.621371;
            byte[] b355 = getBytes("355");
            if (b355 != null && b355.length >= 4) {
                speedClusterKmh = (((b355[0] & 0xFF) << 8) | (b355[1] & 0xFF)) * 0.01;
                speedClusterMph = (((b355[2] & 0xFF) << 8) | (b355[3] & 0xFF)) * 0.01;
            }

            double wheelFR = 0, wheelFL = 0, wheelRR = 0, wheelRL = 0;
            byte[] b284 = getBytes("284"), b285 = getBytes("285");
            if (b284 != null && b284.length >= 6) {
                wheelFR = (((b284[0] & 0xFF) << 8) | (b284[1] & 0xFF)) * 0.005;
                wheelFL = (((b284[2] & 0xFF) << 8) | (b284[3] & 0xFF)) * 0.005;
            }
            if (b285 != null && b285.length >= 4) {
                wheelRR = (((b285[0] & 0xFF) << 8) | (b285[1] & 0xFF)) * 0.005;
                wheelRL = (((b285[2] & 0xFF) << 8) | (b285[3] & 0xFF)) * 0.005;
            }

            double steeringDeg = 0, steeringRate = 0;
            byte[] b002 = getBytes("002");
            if (b002 != null && b002.length >= 4) {
                short rawS = (short) ((b002[0] & 0xFF) | ((b002[1] & 0xFF) << 8));
                steeringDeg = rawS * 0.1;
                steeringRate = (b002[2] & 0xFF);
            }

            int brakePrs = 0;
            double accelG = 0;
            byte[] b292 = getBytes("292");
            if (b292 != null && b292.length >= 7) {
                brakePrs = b292[6] & 0xFF;
                if (brakePrs > 2) brakePedal = true;
                int rawG = ((b292[0] & 0xFF) << 8) | (b292[1] & 0xFF);
                accelG = Math.round(((rawG * 0.0005 - 16.5) / 9.81) * 100.0) / 100.0;
            }

            long odoKm = 0;
            boolean handbrake = false;
            byte[] b5C5 = getBytes("5C5");
            if (b5C5 != null && b5C5.length >= 4) {
                odoKm = ((b5C5[1] & 0xFFL) << 16) | ((b5C5[2] & 0xFFL) << 8) | (b5C5[3] & 0xFFL);
                handbrake = (b5C5[0] & 0x04) != 0;
            }

            String gear = "--";
            byte[] b421 = getBytes("421");
            if (b421 != null && b421.length >= 1) gear = decodeGear(b421[0] & 0xFF);

            boolean doorFL=false, doorFR=false, doorRL=false, doorRR=false, trunk=false;
            boolean lPark=false, lLow=false, lHigh=false, tLeft=false, tRight=false, acc=false, ign=false;
            byte[] b60D = getBytes("60D"), b625 = getBytes("625");
            if (b60D != null && b60D.length >= 2) {
                int d0 = b60D[0] & 0xFF, d1 = b60D[1] & 0xFF;
                lLow = (d0 & 0x02) != 0; lPark = (d0 & 0x04) != 0;
                doorFL = (d0 & 0x08) != 0; doorFR = (d0 & 0x10) != 0;
                doorRL = (d0 & 0x20) != 0; doorRR = (d0 & 0x40) != 0; trunk = (d0 & 0x80) != 0;
                acc = (d1 & 0x02) != 0; ign = (d1 & 0x04) != 0;
                lHigh = (d1 & 0x08) != 0; tLeft = (d1 & 0x20) != 0; tRight = (d1 & 0x40) != 0;
            }
            if (b625 != null && b625.length >= 2) {
                int p1 = b625[1] & 0xFF;
                if ((p1 & 0x40) != 0) lPark = true;
                if ((p1 & 0x20) != 0) lLow = true;
                if ((p1 & 0x10) != 0) lHigh = true;
            }

            double coolantC = 0; boolean hasCoolant = false; int cruiseSet = 0;
            byte[] b551 = getBytes("551");
            if (b551 != null && b551.length >= 6) {
                coolantC = (b551[0] & 0xFF) - 40.0; hasCoolant = true;
                cruiseSet = ((b551[4] & 0xFF) == 0xFF) ? 0 : (b551[4] & 0xFF);
            }
            double ambientC = 0; boolean hasAmbient = false;
            byte[] b54C = getBytes("54C");
            if (b54C != null && b54C.length >= 7) { ambientC = (b54C[6] & 0xFF) * 0.5 - 40.0; hasAmbient = true; }
            int hvacBlower = 0; boolean hvacOn = false;
            byte[] b54B = getBytes("54B");
            if (b54B != null && b54B.length >= 7) { hvacOn = (b54B[0] & 0x80) != 0; hvacBlower = b54B[3] & 0x0F; }
            boolean keyPres = false, bcmBlower = false, oilWarn = false;
            byte[] b358 = getBytes("358");
            if (b358 != null && b358.length >= 4) {
                keyPres = (b358[0] & 0x01) != 0; bcmBlower = (b358[1] & 0x40) != 0; oilWarn = (b358[3] & 0x20) != 0;
            }
            double tpFL=0, tpFR=0, tpRL=0, tpRR=0;
            byte[] b385 = getBytes("385");
            if (b385 != null && b385.length >= 6) {
                tpFL=(b385[2]&0xFF)*0.25; tpFR=(b385[3]&0xFF)*0.25; tpRL=(b385[4]&0xFF)*0.25; tpRR=(b385[5]&0xFF)*0.25;
            }
            int fuelPulse = 0, ecmTempRaw = 0, transRpm = 0;
            byte[] b580 = getBytes("580"), b176 = getBytes("176");
            if (b580 != null && b580.length >= 4) { ecmTempRaw = b580[1] & 0xFF; fuelPulse = b580[3] & 0xFF; }
            if (b176 != null && b176.length >= 4) transRpm = ((b176[2] & 0xFF) << 8) | (b176[3] & 0xFF);

            StringBuilder sb = new StringBuilder(4096);
            sb.append("{\"ts\":").append(nowMs).append(",\"connected\":").append(btConnected)
              .append(",\"status\":\"").append(jsonEsc(btStatus)).append("\",\"mode\":\"").append(jsonEsc(pollMode))
              .append("\",\"device\":\"").append(jsonEsc(deviceName)).append("\",\"mac\":\"").append(jsonEsc(targetMac))
              .append("\",\"transport\":\"").append(jsonEsc(activeTransportName))
              .append("\",\"adapter\":\"").append(jsonEsc(adapterVersion)).append("\",\"protocol\":\"").append(jsonEsc(protocol))
              .append("\",\"totalFrames\":").append(totalFrames).append(",\"fps\":").append(fmt(framesPerSec, 1))
              .append(",\"rpmHz\":").append(fmt(rpmHz, 1)).append(",\"bodyHz\":").append(fmt(bodyHz, 1))
              .append(",\"bufFull\":").append(bufferFullCount.get()).append(",\"cycles\":").append(cycleCount)
              .append(",\"dtcCount\":").append(lastTotalDtcs).append(",\"android\":true,\"metrics\":{")
              .append("\"rpm\":").append(fmt(rpm, 0)).append(",\"speedKmh\":").append(fmt(speedKmh, 1))
              .append(",\"speedClusterKmh\":").append(fmt(speedClusterKmh, 1)).append(",\"speedMph\":").append(fmt(speedClusterMph, 1))
              .append(",\"odometerKm\":").append(odoKm).append(",\"voltage\":").append(fmt(batteryVoltage, 1))
              .append(",\"gear\":\"").append(jsonEsc(gear)).append("\",\"throttlePct\":").append(fmt(throttlePct, 1))
              .append(",\"engineLoadRaw\":").append(fmt(engineLoadRaw, 0))
              .append(",\"coolantC\":").append(hasCoolant ? fmt(coolantC, 0) : "null")
              .append(",\"ambientC\":").append(hasAmbient ? fmt(ambientC, 1) : "null")
              .append(",\"steeringDeg\":").append(fmt(steeringDeg, 1)).append(",\"steeringRate\":").append(fmt(steeringRate, 1))
              .append(",\"brakePedal\":").append(brakePedal).append(",\"brakePressure\":").append(brakePrs)
              .append(",\"accelG\":").append(fmt(accelG, 2)).append(",\"handbrake\":").append(handbrake)
              .append(",\"engineRunning\":").append(engineRunning).append(",\"acOn\":").append(acOn)
              .append(",\"hvacOn\":").append(hvacOn).append(",\"hvacBlower\":").append(hvacBlower)
              .append(",\"cruiseSetKmh\":").append(cruiseSet).append(",\"tcsOff\":").append(tcsOff)
              .append(",\"oilWarning\":").append(oilWarn).append(",\"keyPresent\":").append(keyPres)
              .append(",\"bcmBlower\":").append(bcmBlower).append(",\"fuelPulse\":").append(fuelPulse)
              .append(",\"ecmTempRaw\":").append(ecmTempRaw).append(",\"transRpm\":").append(transRpm)
              .append(",\"wheels\":{\"fl\":").append(fmt(wheelFL,1)).append(",\"fr\":").append(fmt(wheelFR,1))
              .append(",\"rl\":").append(fmt(wheelRL,1)).append(",\"rr\":").append(fmt(wheelRR,1)).append("}")
              .append(",\"tpms\":{\"fl\":").append(fmt(tpFL,1)).append(",\"fr\":").append(fmt(tpFR,1))
              .append(",\"rl\":").append(fmt(tpRL,1)).append(",\"rr\":").append(fmt(tpRR,1)).append("}")
              .append(",\"doors\":{\"fl\":").append(doorFL).append(",\"fr\":").append(doorFR)
              .append(",\"rl\":").append(doorRL).append(",\"rr\":").append(doorRR).append(",\"trunk\":").append(trunk).append("}")
              .append(",\"lights\":{\"parking\":").append(lPark).append(",\"lowBeam\":").append(lLow)
              .append(",\"highBeam\":").append(lHigh).append(",\"turnLeft\":").append(tLeft)
              .append(",\"turnRight\":").append(tRight).append(",\"acc\":").append(acc).append(",\"ign\":").append(ign).append("}")
              .append("},\"frames\":[");
            boolean first = true;
            for (CanFrameState f : frames.values()) {
                if (!first) sb.append(",");
                first = false;
                sb.append("{\"id\":\"").append(f.id).append("\",\"dlc\":").append(f.dlc).append(",\"hex\":\"")
                  .append(f.hex).append("\",\"count\":").append(f.count).append(",\"ageMs\":")
                  .append(Math.max(0, nowMs - f.lastSeenMs)).append("}");
            }
            sb.append("]}");
            return sb.toString();
        }
    }

    private void broadcastState() {
        if (sseClients.isEmpty()) return;
        String msg = "data: " + buildStateJson() + "\n\n";
        for (Map.Entry<Integer, PrintWriter> kv : sseClients.entrySet()) {
            PrintWriter pw = kv.getValue();
            pw.print(msg);
            pw.flush();
            if (pw.checkError()) {
                sseClients.remove(kv.getKey());
                try { pw.close(); } catch (Throwable ignored) {}
            }
        }
    }

    // --- Embedded Local Loopback HTTP + SSE Server ---
    private void httpAcceptLoop() {
        try {
            serverSocket = new ServerSocket(httpPort, 16, InetAddress.getByName("127.0.0.1"));
            while (running) {
                Socket sock = serverSocket.accept();
                httpPool.execute(() -> handleHttp(sock));
            }
        } catch (IOException e) {
            if (running) Log.e(TAG, "HTTP server stopped: " + e.getMessage());
        }
    }

    private static String getParam(String q, String key) {
        if (q == null || q.isEmpty()) return "";
        for (String p : q.split("&")) {
            int eq = p.indexOf('=');
            if (eq > 0 && p.substring(0, eq).equalsIgnoreCase(key)) {
                try { return URLDecoder.decode(p.substring(eq + 1), "UTF-8"); } catch (Exception e) { return p.substring(eq + 1); }
            }
        }
        return "";
    }

    private String execDiagSync(DiagJob job, int timeoutMs) {
        if (!btConnected) return "{\"ok\":false,\"message\":\"OBD Bluetooth not connected yet.\"}";
        diagQueue.add(job);
        try {
            if (!job.done.await(timeoutMs, TimeUnit.MILLISECONDS)) {
                return "{\"ok\":false,\"message\":\"Diagnostic command timed out.\"}";
            }
        } catch (InterruptedException e) {
            return "{\"ok\":false,\"message\":\"Interrupted\"}";
        }
        return (job.resultJson != null) ? job.resultJson : "{\"ok\":false,\"message\":\"Empty response\"}";
    }

    private void handleHttp(Socket sock) {
        try {
            sock.setTcpNoDelay(true);
            BufferedReader br = new BufferedReader(new InputStreamReader(sock.getInputStream(), StandardCharsets.US_ASCII));
            String reqLine = br.readLine();
            if (reqLine == null || reqLine.isEmpty()) { sock.close(); return; }
            String hdr;
            while ((hdr = br.readLine()) != null && !hdr.isEmpty()) {}

            String[] parts = reqLine.split(" ");
            String rawPath = parts.length >= 2 ? parts[1] : "/";
            String path = rawPath, query = "";
            int q = rawPath.indexOf('?');
            if (q >= 0) { path = rawPath.substring(0, q); query = rawPath.substring(q + 1); }

            OutputStream os = sock.getOutputStream();

            if ("/api/stream".equals(path)) {
                PrintWriter pw = new PrintWriter(new OutputStreamWriter(os, StandardCharsets.UTF_8), false);
                pw.print("HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nCache-Control: no-cache\r\nConnection: keep-alive\r\nAccess-Control-Allow-Origin: *\r\n\r\n");
                pw.print("data: " + buildStateJson() + "\n\n");
                pw.flush();
                int cid = nextClientId.incrementAndGet();
                sseClients.put(cid, pw);
                try {
                    while (running && !sock.isClosed() && !pw.checkError()) {
                        Thread.sleep(500);
                    }
                } catch (InterruptedException ignored) {
                } finally {
                    sseClients.remove(cid);
                    try { pw.close(); } catch (Throwable ignored) {}
                    try { sock.close(); } catch (Throwable ignored) {}
                }
                return;
            }

            if ("/api/state".equals(path)) {
                sendResp(os, "200 OK", "application/json; charset=utf-8", buildStateJson().getBytes(StandardCharsets.UTF_8));
            } else if ("/api/mode".equals(path)) {
                if (query.contains("turbo")) pollMode = "turbo";
                else if (query.contains("balanced")) pollMode = "balanced";
                else if (query.contains("all")) pollMode = "all";
                sendResp(os, "200 OK", "application/json", ("{\"mode\":\"" + pollMode + "\"}").getBytes(StandardCharsets.UTF_8));
                broadcastState();
            } else if ("/api/bt/devices".equals(path)) {
                List<BtTransport.DeviceEntry> list = BtTransport.discoverDevices(appCtx, 3500);
                StringBuilder sb = new StringBuilder("{\"currentMac\":\"").append(jsonEsc(targetMac))
                    .append("\",\"transport\":\"").append(jsonEsc(transportPref)).append("\",\"devices\":[");
                for (int i = 0; i < list.size(); i++) {
                    BtTransport.DeviceEntry d = list.get(i);
                    if (i > 0) sb.append(",");
                    sb.append("{\"mac\":\"").append(jsonEsc(d.mac)).append("\",\"name\":\"").append(jsonEsc(d.name))
                      .append("\",\"kind\":\"").append(jsonEsc(d.kind)).append("\",\"rssi\":").append(d.rssi).append("}");
                }
                sb.append("]}");
                sendResp(os, "200 OK", "application/json; charset=utf-8", sb.toString().getBytes(StandardCharsets.UTF_8));
            } else if ("/api/bt/connect".equals(path)) {
                requestReconnect(getParam(query, "mac"), getParam(query, "name"), getParam(query, "type"));
                sendResp(os, "200 OK", "application/json", "{\"ok\":true}".getBytes(StandardCharsets.UTF_8));
            } else if ("/api/diag".equals(path)) {
                sendResp(os, "200 OK", "application/json; charset=utf-8", buildDiagJson().getBytes(StandardCharsets.UTF_8));
            } else if ("/api/diag/scan".equals(path)) {
                DiagJob j = new DiagJob(); j.kind = "scan";
                sendResp(os, "200 OK", "application/json; charset=utf-8", execDiagSync(j, 45000).getBytes(StandardCharsets.UTF_8));
            } else if ("/api/diag/clear".equals(path)) {
                DiagJob j = new DiagJob(); j.kind = "clear"; j.arg1 = getParam(query, "ecu");
                sendResp(os, "200 OK", "application/json; charset=utf-8", execDiagSync(j, 45000).getBytes(StandardCharsets.UTF_8));
            } else if ("/api/action".equals(path)) {
                DiagJob j = new DiagJob(); j.kind = "action"; j.arg1 = getParam(query, "name");
                sendResp(os, "200 OK", "application/json; charset=utf-8", execDiagSync(j, 15000).getBytes(StandardCharsets.UTF_8));
            } else if ("/api/diag/raw".equals(path)) {
                DiagJob j = new DiagJob(); j.kind = "raw";
                j.arg1 = getParam(query, "ecu"); j.arg2 = getParam(query, "cmd");
                j.useSession = "1".equals(getParam(query, "ses"));
                sendResp(os, "200 OK", "application/json; charset=utf-8", execDiagSync(j, 15000).getBytes(StandardCharsets.UTF_8));
            } else if (path.startsWith("/assets/")) {
                String fname = path.substring("/assets/".length());
                if (fname.contains("..") || fname.startsWith("/") || fname.contains("\\")) {
                    sendResp(os, "403 Forbidden", "text/plain", "Forbidden".getBytes(StandardCharsets.UTF_8));
                } else {
                    try (InputStream ais = appCtx.getAssets().open(fname);
                         ByteArrayOutputStream bos = new ByteArrayOutputStream()) {
                        byte[] buf = new byte[16384];
                        int n;
                        while ((n = ais.read(buf)) > 0) bos.write(buf, 0, n);
                        String low = fname.toLowerCase(Locale.US);
                        String mime = low.endsWith(".js") ? "application/javascript; charset=utf-8"
                                    : low.endsWith(".json") ? "application/json; charset=utf-8"
                                    : low.endsWith(".css") ? "text/css; charset=utf-8"
                                    : low.endsWith(".png") ? "image/png"
                                    : low.endsWith(".webp") ? "image/webp"
                                    : (low.endsWith(".jpg") || low.endsWith(".jpeg")) ? "image/jpeg"
                                    : low.endsWith(".svg") ? "image/svg+xml"
                                    : low.endsWith(".glb") ? "model/gltf-binary"
                                    : "application/octet-stream";
                        boolean cacheable = low.endsWith(".webp") || low.endsWith(".png")
                                         || low.endsWith(".jpg") || low.endsWith(".jpeg")
                                         || low.endsWith(".svg") || low.endsWith(".glb");
                        sendResp(os, "200 OK", mime, bos.toByteArray(), cacheable ? "public, max-age=86400" : "no-cache");
                    } catch (IOException ex) {
                        sendResp(os, "404 Not Found", "text/plain", "Asset not found".getBytes(StandardCharsets.UTF_8));
                    }
                }
            } else if ("/favicon.ico".equals(path)) {
                sendResp(os, "204 No Content", "image/x-icon", new byte[0], "public, max-age=86400");
            } else if ("/".equals(path) || "/index.html".equals(path)) {
                sendResp(os, "200 OK", "text/html; charset=utf-8", cachedIndexHtml);
            } else {
                sendResp(os, "404 Not Found", "text/plain", "Not Found".getBytes(StandardCharsets.UTF_8));
            }
            sock.close();
        } catch (Throwable ignored) {
            try { sock.close(); } catch (Throwable ignored2) {}
        }
    }

    private static void sendResp(OutputStream os, String status, String ct, byte[] body) throws IOException {
        sendResp(os, status, ct, body, "no-cache");
    }

    private static void sendResp(OutputStream os, String status, String ct, byte[] body, String cacheControl) throws IOException {
        String hdr = "HTTP/1.1 " + status + "\r\nContent-Type: " + ct + "\r\nContent-Length: " + body.length +
                     "\r\nCache-Control: " + cacheControl + "\r\nAccess-Control-Allow-Origin: *\r\nConnection: close\r\n\r\n";
        os.write(hdr.getBytes(StandardCharsets.US_ASCII));
        os.write(body);
        os.flush();
    }
}
