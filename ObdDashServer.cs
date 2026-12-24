using System;
using System.Collections.Concurrent;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Net;
using System.Net.Sockets;
using System.Text;
using System.Threading;
using Windows.Devices.Bluetooth;
using Windows.Devices.Bluetooth.GenericAttributeProfile;
using Windows.Foundation;
using Windows.Storage.Streams;

class CanFrameState {
    public string Id;
    public int Dlc;
    public byte[] Bytes;
    public string Hex;
    public long Count;
    public long LastSeenMs;
}

class DtcEntry {
    public string EcuId;
    public string EcuName;
    public string Code;
    public string StatusHex;
    public string StatusText;
    public bool IsActive;
    public string Description;
    public string Source;
}

class EcuScanResult {
    public string TxId;
    public string RxId;
    public string Name;
    public bool Online;
    public int DtcCount;
    public string RawResponse;
    public List<DtcEntry> Dtcs = new List<DtcEntry>();
}

class DiagJob {
    public string Kind; // "scan", "clear", "action", "raw"
    public string Arg1;
    public string Arg2;
    public bool UseSession;
    public string ResultJson;
    public ManualResetEventSlim Done = new ManualResetEventSlim(false);
}

class ObdDashServer {
    private static readonly object _bleLock = new object();
    private static readonly StringBuilder _rxBuf = new StringBuilder();
    private static readonly StringBuilder _streamLineBuf = new StringBuilder();
    private static readonly AutoResetEvent _dataEvent = new AutoResetEvent(false);
    private static volatile bool _liveStreamParse = false;
    private static volatile bool _streamHitEnd = false;
    private static volatile int _streamFramesInBurst = 0;
    private static readonly HashSet<string> _seenInBurst = new HashSet<string>();
    private static string[] _requiredInBurst = null;
    private static long _lastBroadcastMs = 0;

    private static readonly object _stateLock = new object();
    private static readonly SortedDictionary<string, CanFrameState> _frames = new SortedDictionary<string, CanFrameState>();
    private static readonly Stopwatch _uptime = Stopwatch.StartNew();

    // Last DTC scan cache
    private static readonly object _diagLock = new object();
    private static List<EcuScanResult> _lastScanResults = new List<EcuScanResult>();
    private static string _lastScanTimeStr = "Not scanned yet";
    private static int _lastTotalDtcs = 0;
    private static readonly ConcurrentQueue<DiagJob> _diagQueue = new ConcurrentQueue<DiagJob>();

    // Instant discrete-event change detection
    private static byte _last60D0 = 0, _last60D1 = 0, _last3546 = 0, _last4210 = 0;
    private static int _lastBrakePrs = 0;
    private static double _latestSpeedKmh = 0;

    // Connection / adapter status
    private static volatile bool _running = true;
    private static volatile bool _bleConnected = false;
    private static string _bleStatus = "Initializing...";
    private static string _deviceName = "KONNWEI";
    private static string _deviceMac = "7B:B7:10:07:15:04";
    private static string _adapterVersion = "ELM327";
    private static string _protocol = "ISO 15765-4 (CAN 11/500)";
    private static volatile string _pollMode = "turbo";
    private static double _batteryVoltage = 0.0;
    private static long _totalFrames = 0;
    private static double _framesPerSec = 0.0;
    private static double _rpmHz = 0.0;
    private static double _bodyHz = 0.0;
    private static long _rpmFrameCount = 0;
    private static long _bodyFrameCount = 0;
    private static long _cycleCount = 0;
    private static long _bufferFullCount = 0;

    private static readonly ConcurrentDictionary<int, StreamWriter> _sseClients = new ConcurrentDictionary<int, StreamWriter>();
    private static int _nextClientId = 0;
    private static string _baseDir;

    // All 12 verified 2012 Infiniti M37 (Y51) ECUs including SRS Airbag!
    private static readonly string[][] M37_ECUS = new[] {
        new[] { "7E0", "7E8", "ECM (VQ37VHR Engine)" },
        new[] { "7E1", "7E9", "TCM (7-Speed AT)" },
        new[] { "752", "772", "SRS / Airbag Control" },
        new[] { "740", "760", "ABS / VDC" },
        new[] { "743", "763", "Combination Meter" },
        new[] { "744", "764", "HVAC / Auto Climate" },
        new[] { "745", "765", "BCM (Body Control)" },
        new[] { "747", "767", "EPS / Steering" },
        new[] { "74D", "76D", "IPDM E/R (Relays)" },
        new[] { "710", "730", "I-Key / Steering Lock" },
        new[] { "74F", "76F", "AFS / Memory / Lights" },
        new[] { "754", "774", "Sonar / Parking / AVM" }
    };

    private static readonly Dictionary<string, string> DTC_DESC = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase) {
        { "B1018", "Occupant Classification System (Front Passenger Seat Weight Sensor / Under-Seat Connector)" },
        { "B1017", "Occupant Classification System Communication Circuit" },
        { "B1019", "Occupant Classification System Zero-Point Calibration Required" },
        { "B1049", "Driver Airbag Module (Open Circuit / Clockspring)" },
        { "B1054", "Driver Airbag Module Circuit" },
        { "B1065", "Passenger Airbag Module Circuit" },
        { "B1134", "Side Airbag Module (Driver)" },
        { "B1129", "Side Airbag Module (Passenger)" },
        { "B1209", "Frontal Crash Zone Sensor" },
        { "B1210", "Collision Detection / SRS Event Stored" },
        { "B2631", "Sunload Sensor Circuit (normal at night / dark garage)" },
        { "B2630", "Sunload Sensor Open/Short Circuit" },
        { "B2632", "Ambient / Outside Air Temp Sensor Circuit" },
        { "B2633", "In-Vehicle Cabin Temp Sensor Circuit" },
        { "B2634", "Intake / Evaporator Temp Sensor Circuit" },
        { "B2635", "Air Mix Door Motor (Driver) Circuit" },
        { "B2636", "Air Mix Door Motor (Passenger) Circuit" },
        { "B2637", "Mode Door Motor Circuit" },
        { "B2638", "Intake Door Motor Circuit" },
        { "B2639", "Blower Motor / Amplifier Circuit" },
        { "B263A", "HVAC Refrigerant Pressure Sensor Circuit" },
        { "B2756", "HVAC Mode Door Motor (Driver Side) Actuator / PBR Circuit" },
        { "B2757", "HVAC Mode Door Motor (Driver Side) Position / PBR Feedback Fault" },
        { "B2758", "HVAC Mode Door Motor (Driver Side) Circuit / End-Stop Fault" },
        { "B2562", "Low Battery Voltage Detected by BCM" },
        { "B2553", "Ignition Relay Circuit" },
        { "B2601", "Shift Position / Park Switch Circuit" },
        { "B2604", "PNP / Neutral Switch Circuit" },
        { "B260F", "Engine State Signal Missing" },
        { "B26F1", "Intelligent Key Antenna / Low Battery" },
        { "B2190", "NATS / Immobilizer Antenna Amp" },
        { "B2193", "Chain of BCM-ECM (Immobilizer)" },
        { "U1000", "CAN Communication Circuit" },
        { "U1001", "CAN Communication Bus Off / Line" },
        { "U0100", "Lost Communication With ECM/PCM" },
        { "U0101", "Lost Communication With TCM" },
        { "U0121", "Lost Communication With ABS/VDC" },
        { "U0140", "Lost Communication With BCM" },
        { "U0155", "Lost Communication With Instrument Cluster" },
        { "C1109", "ABS Battery Voltage Abnormal" },
        { "C1110", "ABS Controller Failure" },
        { "C1130", "Engine Signal 1 (ABS/VDC)" },
        { "C1131", "Engine Signal 2 (ABS/VDC)" },
        { "C1143", "Steering Angle Sensor Circuit" },
        { "C1145", "Yaw Rate / Side G-Sensor Circuit" },
        { "C1704", "Low Tire Pressure — Front Left (TPMS)" },
        { "C1705", "Low Tire Pressure — Front Right (TPMS)" },
        { "C1706", "Low Tire Pressure — Rear Right (TPMS)" },
        { "C1707", "Low Tire Pressure — Rear Left (TPMS)" },
        { "P0101", "Mass Air Flow (MAF) Sensor Circuit Range/Performance" },
        { "P0113", "Intake Air Temp Sensor High Input" },
        { "P0118", "Engine Coolant Temp Sensor High Input" },
        { "P0171", "System Too Lean (Bank 1)" },
        { "P0174", "System Too Lean (Bank 2)" },
        { "P0300", "Random/Multiple Cylinder Misfire Detected" },
        { "P0327", "Knock Sensor 1 Circuit Low Input" },
        { "P0335", "Crankshaft Position Sensor Circuit" },
        { "P0340", "Camshaft Position Sensor (Bank 1)" },
        { "P0345", "Camshaft Position Sensor (Bank 2)" },
        { "P0420", "Catalyst System Efficiency Below Threshold (Bank 1)" },
        { "P0430", "Catalyst System Efficiency Below Threshold (Bank 2)" },
        { "P0442", "EVAP Emission Control System Leak (Small)" },
        { "P0455", "EVAP Emission Control System Leak (Gross)" },
        { "P0507", "Idle Air Control System RPM Higher Than Expected" },
        { "P0524", "Engine Oil Pressure Too Low" },
        { "P0720", "Output Speed Sensor Circuit (7AT)" },
        { "P0725", "Engine Speed Input Circuit (7AT)" },
        { "P1078", "Exhaust Valve Timing Control Position Sensor (Bank 1)" },
        { "P1084", "Exhaust Valve Timing Control Position Sensor (Bank 2)" },
        { "P1212", "ABS/TCS Communication Line" }
    };

    private static string LookupDtcDesc(string code) {
        string d;
        if (DTC_DESC.TryGetValue(code, out d)) return d;
        if (code.StartsWith("B26")) return "Infiniti HVAC / Body Sensor Circuit (" + code + ")";
        if (code.StartsWith("B")) return "Body / Comfort System Fault (" + code + ")";
        if (code.StartsWith("C")) return "Chassis / ABS / VDC / TPMS Fault (" + code + ")";
        if (code.StartsWith("U")) return "CAN Network Communication Fault (" + code + ")";
        if (code.StartsWith("P0")) return "Standard Powertrain Fault (" + code + ")";
        if (code.StartsWith("P1")) return "Nissan/Infiniti Powertrain Fault (" + code + ")";
        return "Diagnostic Trouble Code (" + code + ")";
    }

    private static T Await<T>(IAsyncOperation<T> op, int timeoutMs) {
        var mre = new ManualResetEventSlim(false);
        op.Completed = delegate(IAsyncOperation<T> info, AsyncStatus status) { mre.Set(); };
        if (op.Status == AsyncStatus.Started && !mre.Wait(timeoutMs)) {
            throw new TimeoutException("Timed out waiting for " + typeof(T).Name);
        }
        if (op.Status != AsyncStatus.Completed) {
            throw new Exception("WinRT async failed: " + op.Status + " (" + op.ErrorCode + ")");
        }
        return op.GetResults();
    }

    private static void OnValueChanged(GattCharacteristic sender, GattValueChangedEventArgs args) {
        try {
            var reader = DataReader.FromBuffer(args.CharacteristicValue);
            byte[] data = new byte[reader.UnconsumedBufferLength];
            reader.ReadBytes(data);
            string text = Encoding.ASCII.GetString(data);

            bool shouldBroadcast = false;
            lock (_bleLock) {
                _rxBuf.Append(text);
                if (_liveStreamParse) {
                    for (int i = 0; i < text.Length; i++) {
                        char c = text[i];
                        if (c == '\r' || c == '\n') {
                            if (_streamLineBuf.Length > 0) {
                                string ln = _streamLineBuf.ToString();
                                _streamLineBuf.Clear();
                                if (ln.Contains("BUFFER FULL")) {
                                    Interlocked.Increment(ref _bufferFullCount);
                                    _streamHitEnd = true;
                                } else if (ln.Contains("STOPPED") || ln.Contains(">")) {
                                    _streamHitEnd = true;
                                } else {
                                    string parsedId;
                                    bool urgentEvent;
                                    if (ParseSingleLine(ln, out parsedId, out urgentEvent)) {
                                        _streamFramesInBurst++;
                                        _seenInBurst.Add(parsedId);
                                        if (_requiredInBurst != null) {
                                            bool allSeen = true;
                                            for (int r = 0; r < _requiredInBurst.Length; r++) {
                                                if (!_seenInBurst.Contains(_requiredInBurst[r])) {
                                                    allSeen = false;
                                                    break;
                                                }
                                            }
                                            if (allSeen) _streamHitEnd = true;
                                        }
                                        long now = _uptime.ElapsedMilliseconds;
                                        if (urgentEvent || (now - _lastBroadcastMs >= 25)) {
                                            _lastBroadcastMs = now;
                                            shouldBroadcast = true;
                                        }
                                    }
                                }
                            }
                        } else if (c == '>') {
                            _streamHitEnd = true;
                        } else {
                            _streamLineBuf.Append(c);
                        }
                    }
                }
            }
            _dataEvent.Set();

            if (shouldBroadcast) {
                ThreadPool.QueueUserWorkItem(delegate(object o) { BroadcastState(); });
            }
        } catch {}
    }

    private static void WriteBle(GattCharacteristic tx, string text) {
        byte[] payload = Encoding.ASCII.GetBytes(text);
        var writer = new DataWriter();
        writer.WriteBytes(payload);
        IBuffer buf = writer.DetachBuffer();
        GattCommunicationStatus status = Await(tx.WriteValueAsync(buf, GattWriteOption.WriteWithoutResponse), 2500);
        if (status != GattCommunicationStatus.Success) {
            throw new IOException("BLE write failed: " + status);
        }
    }

    private static string SendCmd(GattCharacteristic tx, string cmd, int timeoutMs) {
        lock (_bleLock) {
            _liveStreamParse = false;
            _requiredInBurst = null;
            _rxBuf.Clear();
        }
        _dataEvent.Reset();
        WriteBle(tx, cmd + "\r");

        var sw = Stopwatch.StartNew();
        while (sw.ElapsedMilliseconds < timeoutMs && _running) {
            string current;
            lock (_bleLock) { current = _rxBuf.ToString(); }
            if (current.Contains(">")) return current;
            int remaining = timeoutMs - (int)sw.ElapsedMilliseconds;
            if (remaining <= 0) break;
            _dataEvent.WaitOne(Math.Min(remaining, 10));
        }
        lock (_bleLock) { return _rxBuf.ToString(); }
    }

    private static int StreamBurst(GattCharacteristic tx, int maxWaitMs, string[] requiredIds) {
        lock (_bleLock) {
            _rxBuf.Clear();
            _streamLineBuf.Clear();
            _seenInBurst.Clear();
            _requiredInBurst = requiredIds;
            _streamHitEnd = false;
            _streamFramesInBurst = 0;
            _liveStreamParse = true;
        }
        _dataEvent.Reset();
        WriteBle(tx, "ATMA\r");

        var sw = Stopwatch.StartNew();
        while (sw.ElapsedMilliseconds < maxWaitMs && _running) {
            if (_streamHitEnd) break;
            int remaining = maxWaitMs - (int)sw.ElapsedMilliseconds;
            if (remaining <= 0) break;
            _dataEvent.WaitOne(Math.Min(remaining, 8));
        }

        bool alreadyPrompt;
        int got;
        lock (_bleLock) {
            _liveStreamParse = false;
            _requiredInBurst = null;
            alreadyPrompt = _rxBuf.ToString().Contains(">");
            got = _streamFramesInBurst;
        }

        if (!alreadyPrompt) {
            SendCmd(tx, "", 200);
        }
        return got;
    }

    private static int HexVal(char c) {
        if (c >= '0' && c <= '9') return c - '0';
        if (c >= 'A' && c <= 'F') return c - 'A' + 10;
        if (c >= 'a' && c <= 'f') return c - 'a' + 10;
        return -1;
    }

    private static bool ParseSingleLine(string rawLine, out string outId, out bool urgentEvent) {
        outId = null;
        urgentEvent = false;
        if (string.IsNullOrEmpty(rawLine)) return false;
        string t = rawLine.Trim();
        if (t.Length < 5) return false;
        if (t.Contains("STOPPED") || t.Contains("BUFFER") || t.Contains("ERROR") || t.Contains("NO DATA") || t.Contains("OK")) return false;

        string id;
        byte[] data;
        int dlc;

        if (t.IndexOf(' ') < 0) {
            if (t.Length < 5 || t.Length > 19 || ((t.Length - 3) % 2 != 0)) return false;
            if (HexVal(t[0]) < 0 || HexVal(t[1]) < 0 || HexVal(t[2]) < 0) return false;
            id = t.Substring(0, 3).ToUpperInvariant();
            dlc = (t.Length - 3) / 2;
            data = new byte[dlc];
            for (int i = 0; i < dlc; i++) {
                int hi = HexVal(t[3 + i * 2]);
                int lo = HexVal(t[4 + i * 2]);
                if (hi < 0 || lo < 0) return false;
                data[i] = (byte)((hi << 4) | lo);
            }
        } else {
            string[] parts = t.Split(new[] { ' ' }, StringSplitOptions.RemoveEmptyEntries);
            if (parts.Length < 2 || parts[0].Length != 3) return false;
            id = parts[0].ToUpperInvariant();
            int start = 1;
            if (parts.Length >= 3 && parts[1].Length == 1 && int.TryParse(parts[1], out dlc) && dlc <= 8 && parts.Length >= 2 + dlc) {
                start = 2;
            } else {
                dlc = parts.Length - 1;
                if (dlc > 8) return false;
            }
            data = new byte[dlc];
            for (int i = 0; i < dlc; i++) {
                byte b;
                if (parts[start + i].Length != 2 || !byte.TryParse(parts[start + i], NumberStyles.HexNumber, CultureInfo.InvariantCulture, out b)) return false;
                data[i] = b;
            }
        }

        var hexSb = new StringBuilder(dlc * 3);
        for (int i = 0; i < dlc; i++) {
            if (i > 0) hexSb.Append(' ');
            hexSb.Append(data[i].ToString("X2"));
        }

        long nowMs = _uptime.ElapsedMilliseconds;
        lock (_stateLock) {
            CanFrameState st;
            if (!_frames.TryGetValue(id, out st)) {
                st = new CanFrameState { Id = id };
                _frames[id] = st;
            }
            st.Dlc = dlc;
            st.Bytes = data;
            st.Hex = hexSb.ToString();
            st.Count++;
            st.LastSeenMs = nowMs;
            _totalFrames++;

            if (id == "180") {
                _rpmFrameCount++;
            } else if (id == "60D" && dlc >= 2) {
                _bodyFrameCount++;
                if (data[0] != _last60D0 || data[1] != _last60D1) {
                    _last60D0 = data[0];
                    _last60D1 = data[1];
                    urgentEvent = true;
                }
            } else if (id == "354" && dlc >= 7) {
                _latestSpeedKmh = ((data[0] << 8) | data[1]) * 0.01;
                if (data[6] != _last3546) {
                    _last3546 = data[6];
                    urgentEvent = true;
                }
            } else if (id == "292" && dlc >= 7) {
                if (Math.Abs(data[6] - _lastBrakePrs) >= 2) {
                    _lastBrakePrs = data[6];
                    urgentEvent = true;
                }
            } else if (id == "421" && dlc >= 1) {
                if (data[0] != _last4210) {
                    _last4210 = data[0];
                    urgentEvent = true;
                }
            }
        }
        outId = id;
        return true;
    }

    // --- ISO-TP Multi-Frame Reassembler for ELM327 Diagnostics ---
    private static List<byte> ExtractIsoTpPayload(string raw, string expectedRxId) {
        var result = new List<byte>();
        if (string.IsNullOrEmpty(raw)) return result;
        string[] lines = raw.Split(new[] { '\r', '\n' }, StringSplitOptions.RemoveEmptyEntries);
        int expectedLen = -1;

        foreach (var line in lines) {
            string t = line.Trim();
            if (t.Length < 4 || t == ">" || t.Contains("NO DATA") || t.Contains("ERROR") || t.Contains("STOPPED") || t.Contains("SEARCHING")) continue;
            string[] parts = t.Split(new[] { ' ' }, StringSplitOptions.RemoveEmptyEntries);
            if (parts.Length < 2) continue;

            int idx = 0;
            if (parts[0].Length == 3) {
                if (!string.IsNullOrEmpty(expectedRxId) && !parts[0].Equals(expectedRxId, StringComparison.OrdinalIgnoreCase)) continue;
                idx = 1;
            }
            var frame = new List<byte>();
            for (int i = idx; i < parts.Length; i++) {
                byte b;
                if (parts[i].Length == 2 && byte.TryParse(parts[i], NumberStyles.HexNumber, CultureInfo.InvariantCulture, out b)) {
                    frame.Add(b);
                }
            }
            if (frame.Count < 2) continue;

            byte pci = frame[0];
            int frameType = (pci >> 4) & 0x0F;
            if (frameType == 0) {
                // Single Frame: low nibble is payload length
                int len = pci & 0x0F;
                for (int i = 1; i < frame.Count && i <= len; i++) result.Add(frame[i]);
                return result;
            } else if (frameType == 1 && frame.Count >= 3) {
                // First Frame: 12-bit length
                expectedLen = ((pci & 0x0F) << 8) | frame[1];
                for (int i = 2; i < frame.Count; i++) result.Add(frame[i]);
            } else if (frameType == 2) {
                // Consecutive Frame
                for (int i = 1; i < frame.Count; i++) {
                    if (expectedLen < 0 || result.Count < expectedLen) result.Add(frame[i]);
                }
            }
        }
        return result;
    }

    private static string DecodeDtcCode(byte b1, byte b2) {
        char[] prefix = new[] { 'P', 'C', 'B', 'U' };
        char p = prefix[(b1 >> 6) & 0x03];
        int d1 = (b1 >> 4) & 0x03;
        int d2 = b1 & 0x0F;
        int d3 = (b2 >> 4) & 0x0F;
        int d4 = b2 & 0x0F;
        return string.Format("{0}{1:X1}{2:X1}{3:X1}{4:X1}", p, d1, d2, d3, d4);
    }

    private static string DecodeUdsStatus(byte st, out bool isActive) {
        isActive = ((st & 0x01) != 0) || ((st & 0x08) != 0);
        var flags = new List<string>();
        if ((st & 0x01) != 0) flags.Add("CURRENT");
        if ((st & 0x08) != 0) flags.Add("CONFIRMED");
        if ((st & 0x04) != 0) flags.Add("PENDING");
        if ((st & 0x80) != 0) flags.Add("MIL");
        if (flags.Count == 0) flags.Add("PAST/STORED");
        return string.Join(" · ", flags);
    }

    private static string CleanRaw(string s) {
        if (s == null) return "";
        return s.Replace("\r", " | ").Replace("\n", "").Replace(">", "").Trim();
    }

    private static void EnterDiagMode(GattCharacteristic tx) {
        SendCmd(tx, "ATAR", 400);
        SendCmd(tx, "ATCRA", 400);
        SendCmd(tx, "ATS1", 400);
        SendCmd(tx, "ATH1", 400);
        SendCmd(tx, "ATCAF1", 400);
        SendCmd(tx, "ATAL", 400);
        SendCmd(tx, "ATST32", 400);
    }

    private static void RestoreStreamMode(GattCharacteristic tx) {
        SendCmd(tx, "ATFCSM 0", 400);
        SendCmd(tx, "ATCRA", 400);
        SendCmd(tx, "ATS0", 400);
        SendCmd(tx, "ATD0", 400);
        SendCmd(tx, "ATH1", 400);
        SendCmd(tx, "ATCAF0", 400);
    }

    private static void SetupEcuAddressing(GattCharacteristic tx, string txId, string rxId) {
        SendCmd(tx, "ATSH " + txId, 350);
        if (!string.IsNullOrEmpty(rxId)) {
            SendCmd(tx, "ATCRA " + rxId, 350);
        } else {
            SendCmd(tx, "ATCRA", 350);
        }
        // Configure ISO-TP Flow Control for multi-frame responses on non-7E0 ECUs!
        SendCmd(tx, "ATFCSH " + txId, 350);
        SendCmd(tx, "ATFCSD 300000", 350);
        SendCmd(tx, "ATFCSM 1", 350);
    }

    private static string RunFullDtcScan(GattCharacteristic tx) {
        Console.WriteLine("[DIAG] Starting full 8-ECU DTC scan...");
        EnterDiagMode(tx);
        var results = new List<EcuScanResult>();
        int totalDtcs = 0;

        try {
            foreach (var e in M37_ECUS) {
                string txId = e[0], rxId = e[1], name = e[2];
                var er = new EcuScanResult { TxId = txId, RxId = rxId, Name = name };
                SetupEcuAddressing(tx, txId, rxId);

                var seenCodes = new HashSet<string>();

                // 1) For ECM (7E0), also check standard OBD-II Mode 03 (Stored) & 0A (Permanent)
                if (txId == "7E0") {
                    foreach (var mode in new[] { new[] { "03", "OBD Stored" }, new[] { "0A", "OBD Permanent" } }) {
                        string rObd = SendCmd(tx, mode[0], 1100);
                        if (!rObd.Contains("NO DATA")) {
                            er.Online = true;
                            var bytes = ExtractIsoTpPayload(rObd, rxId);
                            // 43 <count> <hi> <lo> ...
                            if (bytes.Count >= 4 && (bytes[0] == 0x43 || bytes[0] == 0x4A)) {
                                int cnt = bytes[1];
                                for (int i = 2; i + 1 < bytes.Count && (i - 2) / 2 < cnt; i += 2) {
                                    if (bytes[i] == 0 && bytes[i + 1] == 0) continue;
                                    string code = DecodeDtcCode(bytes[i], bytes[i + 1]);
                                    if (seenCodes.Add(code)) {
                                        er.Dtcs.Add(new DtcEntry {
                                            EcuId = txId, EcuName = name, Code = code,
                                            StatusHex = "OBD", StatusText = mode[1],
                                            IsActive = true, Description = LookupDtcDesc(code), Source = mode[1]
                                        });
                                    }
                                }
                            }
                        }
                    }
                }

                // 2) Try UDS 19 02 FF directly first, then inside Consult-III 10 C0 session if needed!
                string r19 = SendCmd(tx, "1902FF", 1300);
                var payload = ExtractIsoTpPayload(r19, rxId);

                if (payload.Count == 0 || (payload.Count >= 3 && payload[0] == 0x7F)) {
                    // Enter Nissan Consult-III Diagnostic Session (10 C0) and retry!
                    string sRes = SendCmd(tx, "10C0", 700);
                    if (!sRes.Contains("NO DATA")) er.Online = true;
                    r19 = SendCmd(tx, "1902FF", 1400);
                    payload = ExtractIsoTpPayload(r19, rxId);
                    // Close session cleanly
                    SendCmd(tx, "1081", 350);
                } else {
                    er.Online = true;
                }

                er.RawResponse = CleanRaw(r19);

                // Parse UDS 59 02 <availMask> [DTC_hi DTC_mid DTC_lo Status] * N
                if (payload.Count >= 3 && payload[0] == 0x59 && payload[1] == 0x02) {
                    er.Online = true;
                    for (int i = 3; i + 3 < payload.Count; i += 4) {
                        byte b1 = payload[i], b2 = payload[i + 1], b3 = payload[i + 2], st = payload[i + 3];
                        if (b1 == 0 && b2 == 0) continue;
                        string code = DecodeDtcCode(b1, b2);
                        if (b3 != 0x00) code += "-" + b3.ToString("X2");
                        bool active;
                        string stTxt = DecodeUdsStatus(st, out active);
                        if (seenCodes.Add(code)) {
                            er.Dtcs.Add(new DtcEntry {
                                EcuId = txId, EcuName = name, Code = code,
                                StatusHex = "0x" + st.ToString("X2"), StatusText = stTxt,
                                IsActive = active, Description = LookupDtcDesc(code.Split('-')[0]), Source = "UDS 19 02"
                            });
                        }
                    }
                } else if (!er.Online && !r19.Contains("NO DATA")) {
                    er.Online = true;
                }

                er.DtcCount = er.Dtcs.Count;
                totalDtcs += er.DtcCount;
                results.Add(er);
                Console.WriteLine(string.Format("[DIAG] {0} ({1}): Online={2} DTCs={3} Raw={4}", txId, name, er.Online, er.DtcCount, er.RawResponse));
            }
        } finally {
            RestoreStreamMode(tx);
        }

        lock (_diagLock) {
            _lastScanResults = results;
            _lastTotalDtcs = totalDtcs;
            _lastScanTimeStr = DateTime.Now.ToString("HH:mm:ss");
        }
        return BuildDiagJson();
    }

    private static string RunClearDtcs(GattCharacteristic tx, string targetTxId) {
        if (_latestSpeedKmh > 1.0) {
            return "{\"ok\":false,\"message\":\"Safety interlock: Vehicle must be stationary (0 km/h) to clear DTCs.\"}";
        }
        EnterDiagMode(tx);
        var logs = new List<string>();
        try {
            if (string.IsNullOrEmpty(targetTxId) || targetTxId == "ALL") {
                // Standard OBD-II clear first
                SetupEcuAddressing(tx, "7DF", "");
                logs.Add("OBD 04 => " + CleanRaw(SendCmd(tx, "04", 1200)));
                // Clear each responding Infiniti ECU via 10 C0 + 14 FF FF FF
                foreach (var e in M37_ECUS) {
                    SetupEcuAddressing(tx, e[0], e[1]);
                    SendCmd(tx, "10C0", 500);
                    string r = CleanRaw(SendCmd(tx, "14FFFFFF", 1000));
                    SendCmd(tx, "1081", 300);
                    logs.Add(e[0] + " 14FFFFFF => " + r);
                }
            } else {
                string rxId = "";
                foreach (var e in M37_ECUS) if (e[0].Equals(targetTxId, StringComparison.OrdinalIgnoreCase)) rxId = e[1];
                SetupEcuAddressing(tx, targetTxId, rxId);
                if (targetTxId == "7E0") logs.Add("7E0 04 => " + CleanRaw(SendCmd(tx, "04", 1000)));
                SendCmd(tx, "10C0", 500);
                string r = CleanRaw(SendCmd(tx, "14FFFFFF", 1000));
                SendCmd(tx, "1081", 300);
                logs.Add(targetTxId + " 14FFFFFF => " + r);
            }
        } finally {
            RestoreStreamMode(tx);
        }
        // Re-scan automatically after clearing so UI updates cleanly
        RunFullDtcScan(tx);
        return "{\"ok\":true,\"message\":\"Clear sequence sent & re-scanned.\",\"log\":\"" + JsonEsc(string.Join(" ; ", logs)) + "\",\"diag\":" + BuildDiagJson() + "}";
    }

    private static string RunObdAction(GattCharacteristic tx, string actionName) {
        if (_latestSpeedKmh > 1.0) {
            return "{\"ok\":false,\"action\":\"" + JsonEsc(actionName) + "\",\"message\":\"Safety interlock: Car must be parked/stationary (0 km/h) to trigger OBD actions.\"}";
        }

        // Hardware-verified on live 2012 Infiniti M37 (Y51) CAN bus (0x60D & 0x625)!
        string txId = "745", rxId = "765", lid = "3B", valOn = "02", label = actionName;
        int pulseMs = 1500;

        switch (actionName) {
            // 100% CAN-verified BCM (0x745) Exterior Lights, Turn Signals, Wipers & Chime:
            case "flash_highbeams":
                txId = "745"; rxId = "765"; lid = "3B"; valOn = "02"; pulseMs = 1600; label = "Flash High Beams (BCM 0x3B)"; break;
            case "flash_lowbeams":
                txId = "745"; rxId = "765"; lid = "3B"; valOn = "01"; pulseMs = 1600; label = "Flash Xenon Low Beams (BCM 0x3B)"; break;
            case "flash_fogs":
                txId = "745"; rxId = "765"; lid = "3D"; valOn = "01"; pulseMs = 1600; label = "Flash Front Fog Lamps (BCM 0x3D)"; break;
            case "flash_tail":
                txId = "745"; rxId = "765"; lid = "3A"; valOn = "01"; pulseMs = 1600; label = "Flash Parking / Tail Lamps (BCM 0x3A)"; break;
            case "turn_left":
                txId = "745"; rxId = "765"; lid = "2F"; valOn = "02"; pulseMs = 2200; label = "Left Turn Signal Blink (BCM 0x2F)"; break;
            case "turn_right":
                txId = "745"; rxId = "765"; lid = "2F"; valOn = "01"; pulseMs = 2200; label = "Right Turn Signal Blink (BCM 0x2F)"; break;
            case "wipers_lo":
                txId = "745"; rxId = "765"; lid = "45"; valOn = "02"; pulseMs = 1000; label = "Front Wipers LO (BCM 0x45)"; break;
            case "wipers_hi":
                txId = "745"; rxId = "765"; lid = "45"; valOn = "01"; pulseMs = 1000; label = "Front Wipers HI (BCM 0x45)"; break;
            case "dash_chime":
                txId = "745"; rxId = "765"; lid = "10"; valOn = "01"; pulseMs = 1200; label = "Dashboard Warning Chime (BCM 0x10)"; break;

            // Multi-state BCM (0x745) Door Lock / Unlock candidates (verified [01,02,03] on 0x1C & [01,02] on 0x2E):
            case "lock_doors":
                txId = "745"; rxId = "765"; lid = "1C"; valOn = "01"; pulseMs = 600; label = "Door Lock (BCM 0x1C v01)"; break;
            case "unlock_doors":
                txId = "745"; rxId = "765"; lid = "1C"; valOn = "02"; pulseMs = 600; label = "Door Unlock (BCM 0x1C v02)"; break;
            case "lock_alt_2e":
                txId = "745"; rxId = "765"; lid = "2E"; valOn = "01"; pulseMs = 600; label = "BCM Actuator 0x2E v01 (Lock/Alt)"; break;
            case "unlock_alt_2e":
                txId = "745"; rxId = "765"; lid = "2E"; valOn = "02"; pulseMs = 600; label = "BCM Actuator 0x2E v02 (Unlock/Alt)"; break;

            // 100% CAN-verified IPDM E/R (0x74D) Active Tests:
            case "ipdm_defogger":
                txId = "74D"; rxId = "76D"; lid = "0A"; valOn = "01"; pulseMs = 1800; label = "Rear Window Defogger (IPDM 0x0A)"; break;
            case "ipdm_fan":
                txId = "74D"; rxId = "76D"; lid = "09"; valOn = "02"; pulseMs = 2000; label = "Radiator Cooling Fan MID (IPDM 0x09)"; break;
            case "ipdm_wipers":
                txId = "74D"; rxId = "76D"; lid = "08"; valOn = "01"; pulseMs = 900; label = "IPDM Front Wipers (0x08)"; break;

            default:
                return "{\"ok\":false,\"action\":\"" + JsonEsc(actionName) + "\",\"message\":\"Unknown action\"}";
        }

        string cmdOn = "30" + lid + "20" + valOn;
        string cmdOff = "30" + lid + "2000";

        EnterDiagMode(tx);
        string sesResp = "", actResp = "", offResp = "";
        bool accepted = false;
        try {
            SetupEcuAddressing(tx, txId, rxId);
            sesResp = CleanRaw(SendCmd(tx, "10C0", 700));
            actResp = CleanRaw(SendCmd(tx, cmdOn, 900));
            accepted = actResp.Contains(" 70 " + lid) || actResp.Contains(" 70 ");
            if (accepted && pulseMs > 0) {
                Thread.Sleep(pulseMs);
                offResp = CleanRaw(SendCmd(tx, cmdOff, 700));
            }
            SendCmd(tx, "1081", 350);
        } finally {
            RestoreStreamMode(tx);
        }

        string msg = accepted
            ? (label + " EXECUTED! (ECU " + rxId + " replied positive 70 " + lid + ")")
            : (label + " rejected by ECU " + rxId + ": " + actResp);
        Console.WriteLine("[ACTION] " + label + " | ses=" + sesResp + " | on=" + actResp + " | off=" + offResp);
        return "{\"ok\":" + (accepted ? "true" : "false") +
               ",\"action\":\"" + JsonEsc(actionName) +
               "\",\"label\":\"" + JsonEsc(label) +
               "\",\"message\":\"" + JsonEsc(msg) +
               "\",\"session\":\"" + JsonEsc(sesResp) +
               "\",\"response\":\"" + JsonEsc(actResp) +
               "\",\"offResponse\":\"" + JsonEsc(offResp) + "\"}";
    }

    private static string RunRawDiagCmd(GattCharacteristic tx, string txId, string hexCmd, bool useSession) {
        if (string.IsNullOrEmpty(txId)) txId = "7E0";
        txId = txId.Trim().ToUpperInvariant();
        hexCmd = (hexCmd ?? "").Replace(" ", "").Trim().ToUpperInvariant();
        if (hexCmd.Length < 2) return "{\"ok\":false,\"message\":\"Empty hex command\"}";

        string rxId = "";
        foreach (var e in M37_ECUS) if (e[0] == txId) rxId = e[1];

        EnterDiagMode(tx);
        string ses = "", raw = "";
        try {
            SetupEcuAddressing(tx, txId, rxId);
            if (useSession) ses = CleanRaw(SendCmd(tx, "10C0", 700));
            raw = CleanRaw(SendCmd(tx, hexCmd, 1500));
            if (useSession) SendCmd(tx, "1081", 350);
        } finally {
            RestoreStreamMode(tx);
        }
        return "{\"ok\":true,\"txId\":\"" + JsonEsc(txId) + "\",\"rxId\":\"" + JsonEsc(rxId) +
               "\",\"cmd\":\"" + JsonEsc(hexCmd) + "\",\"session\":\"" + JsonEsc(ses) +
               "\",\"response\":\"" + JsonEsc(raw) + "\"}";
    }

    private static string BuildDiagJson() {
        lock (_diagLock) {
            var sb = new StringBuilder(2048);
            sb.Append("{\"scannedAt\":\"").Append(JsonEsc(_lastScanTimeStr)).Append("\",");
            sb.Append("\"totalDtcs\":").Append(_lastTotalDtcs).Append(",");
            sb.Append("\"ecus\":[");
            for (int i = 0; i < _lastScanResults.Count; i++) {
                var e = _lastScanResults[i];
                if (i > 0) sb.Append(",");
                sb.Append("{\"txId\":\"").Append(e.TxId).Append("\",");
                sb.Append("\"rxId\":\"").Append(e.RxId).Append("\",");
                sb.Append("\"name\":\"").Append(JsonEsc(e.Name)).Append("\",");
                sb.Append("\"online\":").Append(e.Online ? "true" : "false").Append(",");
                sb.Append("\"dtcCount\":").Append(e.DtcCount).Append(",");
                sb.Append("\"raw\":\"").Append(JsonEsc(e.RawResponse)).Append("\",");
                sb.Append("\"dtcs\":[");
                for (int j = 0; j < e.Dtcs.Count; j++) {
                    var d = e.Dtcs[j];
                    if (j > 0) sb.Append(",");
                    sb.Append("{\"code\":\"").Append(JsonEsc(d.Code)).Append("\",");
                    sb.Append("\"statusHex\":\"").Append(JsonEsc(d.StatusHex)).Append("\",");
                    sb.Append("\"status\":\"").Append(JsonEsc(d.StatusText)).Append("\",");
                    sb.Append("\"active\":").Append(d.IsActive ? "true" : "false").Append(",");
                    sb.Append("\"desc\":\"").Append(JsonEsc(d.Description)).Append("\",");
                    sb.Append("\"source\":\"").Append(JsonEsc(d.Source)).Append("\"}");
                }
                sb.Append("]}");
            }
            sb.Append("]}");
            return sb.ToString();
        }
    }

    private static byte[] GetBytes(string id) {
        CanFrameState st;
        if (_frames.TryGetValue(id, out st) && st.Bytes != null) return st.Bytes;
        return null;
    }

    private static string DecodeGear(byte b0) {
        switch (b0) {
            case 0x08: return "P";
            case 0x10: return "R";
            case 0x18: return "N";
            case 0x20: return "D";
            case 0x28: return "DS";
            case 0x30: return "S";
            case 0x80: return "M1";
            case 0x88: return "M2";
            case 0x90: return "M3";
            case 0x98: return "M4";
            case 0xA0: return "M5";
            case 0xA8: return "M6";
            case 0xB0: return "M7";
            default:
                int top = b0 & 0xF8;
                if (top == 0x08) return "P";
                if (top == 0x10) return "R";
                if (top == 0x18) return "N";
                if (top == 0x20) return "D";
                if (top == 0x28) return "DS";
                return "0x" + b0.ToString("X2");
        }
    }

    private static string JsonEsc(string s) {
        if (s == null) return "";
        return s.Replace("\\", "\\\\").Replace("\"", "\\\"").Replace("\r", "").Replace("\n", " ");
    }

    private static string Fmt(double v, int dec) {
        return v.ToString("F" + dec, CultureInfo.InvariantCulture);
    }

    private static string BuildStateJson() {
        lock (_stateLock) {
            long nowMs = _uptime.ElapsedMilliseconds;

            double rpm = 0, throttlePct = 0, engineLoadRaw = 0;
            byte[] b180 = GetBytes("180");
            byte[] b1F9 = GetBytes("1F9");
            if (b180 != null && b180.Length >= 6) {
                int rawRpm = ((b180[0] << 8) | b180[1]) & 0x7FFF;
                rpm = rawRpm * 0.125;
                engineLoadRaw = b180[4];
                throttlePct = Math.Round((b180[5] / 255.0) * 100.0, 1);
            } else if (b1F9 != null && b1F9.Length >= 4) {
                int rawRpm = ((b1F9[2] << 8) | b1F9[3]) & 0x7FFF;
                rpm = rawRpm * 0.125;
            }

            bool engineRunning = rpm > 200;
            bool acCompressorOn = false;
            if (b1F9 != null && b1F9.Length >= 1) {
                if ((b1F9[0] & 0x20) != 0) engineRunning = true;
                acCompressorOn = (b1F9[0] & 0x40) != 0;
            }

            double speedKmh = 0;
            bool brakePedal = false, tcsOff = false;
            byte[] b354 = GetBytes("354");
            if (b354 != null && b354.Length >= 7) {
                speedKmh = ((b354[0] << 8) | b354[1]) * 0.01;
                brakePedal = ((b354[6] & 0x30) != 0);
                tcsOff = (b354[4] & 0x40) != 0;
            }
            double speedClusterKmh = speedKmh;
            double speedClusterMph = speedKmh * 0.621371;
            byte[] b355 = GetBytes("355");
            if (b355 != null && b355.Length >= 4) {
                speedClusterKmh = ((b355[0] << 8) | b355[1]) * 0.01;
                speedClusterMph = ((b355[2] << 8) | b355[3]) * 0.01;
            }

            double wheelFR = 0, wheelFL = 0, wheelRR = 0, wheelRL = 0;
            byte[] b284 = GetBytes("284");
            if (b284 != null && b284.Length >= 6) {
                wheelFR = ((b284[0] << 8) | b284[1]) * 0.005;
                wheelFL = ((b284[2] << 8) | b284[3]) * 0.005;
                if (speedKmh == 0 && b354 == null) speedKmh = ((b284[4] << 8) | b284[5]) * 0.005;
            }
            byte[] b285 = GetBytes("285");
            if (b285 != null && b285.Length >= 4) {
                wheelRR = ((b285[0] << 8) | b285[1]) * 0.005;
                wheelRL = ((b285[2] << 8) | b285[3]) * 0.005;
            }

            double steeringDeg = 0, steeringRate = 0;
            byte[] b002 = GetBytes("002");
            if (b002 != null && b002.Length >= 4) {
                short rawSteer = (short)(b002[0] | (b002[1] << 8));
                steeringDeg = rawSteer * 0.1;
                steeringRate = b002[2] * 1.0;
            }

            int brakePressure = 0;
            double accelG = 0;
            byte[] b292 = GetBytes("292");
            if (b292 != null && b292.Length >= 7) {
                brakePressure = b292[6];
                if (brakePressure > 2) brakePedal = true;
                int rawG = (b292[0] << 8) | b292[1];
                accelG = Math.Round((rawG * 0.0005 - 16.5) / 9.81, 2);
            }

            long odometerKm = 0;
            bool handbrakeOn = false;
            byte[] b5C5 = GetBytes("5C5");
            if (b5C5 != null && b5C5.Length >= 4) {
                odometerKm = (b5C5[1] << 16) | (b5C5[2] << 8) | b5C5[3];
                handbrakeOn = (b5C5[0] & 0x04) != 0;
            }

            string gear = "--";
            byte[] b421 = GetBytes("421");
            if (b421 != null && b421.Length >= 1) gear = DecodeGear(b421[0]);

            bool doorFL = false, doorFR = false, doorRL = false, doorRR = false, trunkOpen = false;
            bool lightsParking = false, lightsLowBeam = false, lightsHighBeam = false;
            bool turnLeft = false, turnRight = false, accOn = false, ignOn = false;
            byte[] b60D = GetBytes("60D");
            if (b60D != null && b60D.Length >= 2) {
                byte d0 = b60D[0], d1 = b60D[1];
                lightsLowBeam = (d0 & 0x02) != 0;
                lightsParking = (d0 & 0x04) != 0;
                doorFL        = (d0 & 0x08) != 0;
                doorFR        = (d0 & 0x10) != 0;
                doorRL        = (d0 & 0x20) != 0;
                doorRR        = (d0 & 0x40) != 0;
                trunkOpen     = (d0 & 0x80) != 0;
                accOn          = (d1 & 0x02) != 0;
                ignOn          = (d1 & 0x04) != 0;
                lightsHighBeam = (d1 & 0x08) != 0;
                turnLeft       = (d1 & 0x20) != 0;
                turnRight      = (d1 & 0x40) != 0;
            }
            byte[] b625 = GetBytes("625");
            if (b625 != null && b625.Length >= 2) {
                if ((b625[1] & 0x40) != 0) lightsParking = true;
                if ((b625[1] & 0x20) != 0) lightsLowBeam = true;
                if ((b625[1] & 0x10) != 0) lightsHighBeam = true;
            }

            double coolantC = 0;
            bool hasCoolant = false;
            int cruiseSetKmh = 0;
            byte[] b551 = GetBytes("551");
            if (b551 != null && b551.Length >= 6) {
                coolantC = b551[0] - 40.0;
                hasCoolant = true;
                cruiseSetKmh = (b551[4] == 0xFF) ? 0 : b551[4];
            }

            double ambientC = 0;
            bool hasAmbient = false;
            byte[] b54C = GetBytes("54C");
            if (b54C != null && b54C.Length >= 7) {
                ambientC = b54C[6] * 0.5 - 40.0;
                hasAmbient = true;
            }

            int hvacBlower = 0;
            bool hvacOn = false;
            byte[] b54B = GetBytes("54B");
            if (b54B != null && b54B.Length >= 7) {
                hvacOn = (b54B[0] & 0x80) != 0;
                hvacBlower = b54B[3] & 0x0F;
            }

            bool keyPresent = false, bcmBlower = false, oilWarning = false;
            byte[] b358 = GetBytes("358");
            if (b358 != null && b358.Length >= 4) {
                keyPresent = (b358[0] & 0x01) != 0;
                bcmBlower = (b358[1] & 0x40) != 0;
                oilWarning = (b358[3] & 0x20) != 0;
            }

            double tpmsFL = 0, tpmsFR = 0, tpmsRL = 0, tpmsRR = 0;
            byte[] b385 = GetBytes("385");
            if (b385 != null && b385.Length >= 6) {
                tpmsFL = b385[2] * 0.25;
                tpmsFR = b385[3] * 0.25;
                tpmsRL = b385[4] * 0.25;
                tpmsRR = b385[5] * 0.25;
            }

            int fuelPulse = 0, ecmTempRaw = 0;
            byte[] b580 = GetBytes("580");
            if (b580 != null && b580.Length >= 4) { ecmTempRaw = b580[1]; fuelPulse = b580[3]; }
            int transRpm = 0;
            byte[] b176 = GetBytes("176");
            if (b176 != null && b176.Length >= 4) transRpm = (b176[2] << 8) | b176[3];

            var sb = new StringBuilder(4096);
            sb.Append("{");
            sb.Append("\"ts\":").Append(nowMs).Append(",");
            sb.Append("\"connected\":").Append(_bleConnected ? "true" : "false").Append(",");
            sb.Append("\"status\":\"").Append(JsonEsc(_bleStatus)).Append("\",");
            sb.Append("\"mode\":\"").Append(JsonEsc(_pollMode)).Append("\",");
            sb.Append("\"device\":\"").Append(JsonEsc(_deviceName)).Append("\",");
            sb.Append("\"mac\":\"").Append(JsonEsc(_deviceMac)).Append("\",");
            sb.Append("\"adapter\":\"").Append(JsonEsc(_adapterVersion)).Append("\",");
            sb.Append("\"protocol\":\"").Append(JsonEsc(_protocol)).Append("\",");
            sb.Append("\"totalFrames\":").Append(_totalFrames).Append(",");
            sb.Append("\"fps\":").Append(Fmt(_framesPerSec, 1)).Append(",");
            sb.Append("\"rpmHz\":").Append(Fmt(_rpmHz, 1)).Append(",");
            sb.Append("\"bodyHz\":").Append(Fmt(_bodyHz, 1)).Append(",");
            sb.Append("\"bufFull\":").Append(_bufferFullCount).Append(",");
            sb.Append("\"cycles\":").Append(_cycleCount).Append(",");
            sb.Append("\"dtcCount\":").Append(_lastTotalDtcs).Append(",");

            sb.Append("\"metrics\":{");
            sb.Append("\"rpm\":").Append(Fmt(rpm, 0)).Append(",");
            sb.Append("\"speedKmh\":").Append(Fmt(speedKmh, 1)).Append(",");
            sb.Append("\"speedClusterKmh\":").Append(Fmt(speedClusterKmh, 1)).Append(",");
            sb.Append("\"speedMph\":").Append(Fmt(speedClusterMph, 1)).Append(",");
            sb.Append("\"odometerKm\":").Append(odometerKm).Append(",");
            sb.Append("\"voltage\":").Append(Fmt(_batteryVoltage, 1)).Append(",");
            sb.Append("\"gear\":\"").Append(JsonEsc(gear)).Append("\",");
            sb.Append("\"throttlePct\":").Append(Fmt(throttlePct, 1)).Append(",");
            sb.Append("\"engineLoadRaw\":").Append(Fmt(engineLoadRaw, 0)).Append(",");
            sb.Append("\"coolantC\":").Append(hasCoolant ? Fmt(coolantC, 0) : "null").Append(",");
            sb.Append("\"ambientC\":").Append(hasAmbient ? Fmt(ambientC, 1) : "null").Append(",");
            sb.Append("\"steeringDeg\":").Append(Fmt(steeringDeg, 1)).Append(",");
            sb.Append("\"steeringRate\":").Append(Fmt(steeringRate, 1)).Append(",");
            sb.Append("\"brakePedal\":").Append(brakePedal ? "true" : "false").Append(",");
            sb.Append("\"brakePressure\":").Append(brakePressure).Append(",");
            sb.Append("\"accelG\":").Append(Fmt(accelG, 2)).Append(",");
            sb.Append("\"handbrake\":").Append(handbrakeOn ? "true" : "false").Append(",");
            sb.Append("\"engineRunning\":").Append(engineRunning ? "true" : "false").Append(",");
            sb.Append("\"acOn\":").Append(acCompressorOn ? "true" : "false").Append(",");
            sb.Append("\"hvacOn\":").Append(hvacOn ? "true" : "false").Append(",");
            sb.Append("\"hvacBlower\":").Append(hvacBlower).Append(",");
            sb.Append("\"cruiseSetKmh\":").Append(cruiseSetKmh).Append(",");
            sb.Append("\"tcsOff\":").Append(tcsOff ? "true" : "false").Append(",");
            sb.Append("\"oilWarning\":").Append(oilWarning ? "true" : "false").Append(",");
            sb.Append("\"keyPresent\":").Append(keyPresent ? "true" : "false").Append(",");
            sb.Append("\"bcmBlower\":").Append(bcmBlower ? "true" : "false").Append(",");
            sb.Append("\"fuelPulse\":").Append(fuelPulse).Append(",");
            sb.Append("\"ecmTempRaw\":").Append(ecmTempRaw).Append(",");
            sb.Append("\"transRpm\":").Append(transRpm).Append(",");
            sb.Append("\"wheels\":{\"fl\":").Append(Fmt(wheelFL, 1)).Append(",\"fr\":").Append(Fmt(wheelFR, 1)).Append(",\"rl\":").Append(Fmt(wheelRL, 1)).Append(",\"rr\":").Append(Fmt(wheelRR, 1)).Append("},");
            sb.Append("\"tpms\":{\"fl\":").Append(Fmt(tpmsFL, 1)).Append(",\"fr\":").Append(Fmt(tpmsFR, 1)).Append(",\"rl\":").Append(Fmt(tpmsRL, 1)).Append(",\"rr\":").Append(Fmt(tpmsRR, 1)).Append("},");
            sb.Append("\"doors\":{\"fl\":").Append(doorFL ? "true" : "false").Append(",\"fr\":").Append(doorFR ? "true" : "false").Append(",\"rl\":").Append(doorRL ? "true" : "false").Append(",\"rr\":").Append(doorRR ? "true" : "false").Append(",\"trunk\":").Append(trunkOpen ? "true" : "false").Append("},");
            sb.Append("\"lights\":{\"parking\":").Append(lightsParking ? "true" : "false").Append(",\"lowBeam\":").Append(lightsLowBeam ? "true" : "false").Append(",\"highBeam\":").Append(lightsHighBeam ? "true" : "false").Append(",\"turnLeft\":").Append(turnLeft ? "true" : "false").Append(",\"turnRight\":").Append(turnRight ? "true" : "false").Append(",\"acc\":").Append(accOn ? "true" : "false").Append(",\"ign\":").Append(ignOn ? "true" : "false").Append("}");
            sb.Append("},");

            sb.Append("\"frames\":[");
            bool first = true;
            foreach (var kv in _frames) {
                var f = kv.Value;
                if (!first) sb.Append(",");
                first = false;
                long ageMs = Math.Max(0, nowMs - f.LastSeenMs);
                sb.Append("{\"id\":\"").Append(f.Id).Append("\",\"dlc\":").Append(f.Dlc).Append(",\"hex\":\"").Append(f.Hex).Append("\",\"count\":").Append(f.Count).Append(",\"ageMs\":").Append(ageMs).Append("}");
            }
            sb.Append("]}");
            return sb.ToString();
        }
    }

    private static void BroadcastState() {
        if (_sseClients.IsEmpty) return;
        string json = BuildStateJson();
        string msg = "data: " + json + "\n\n";
        foreach (var kv in _sseClients) {
            try {
                kv.Value.Write(msg);
                kv.Value.Flush();
            } catch {
                StreamWriter removed;
                _sseClients.TryRemove(kv.Key, out removed);
                try { if (removed != null) removed.Dispose(); } catch {}
            }
        }
    }

    private static void SetMaskFilter(GattCharacteristic tx, string mask, string filter, ref string curMask, ref string curFilter) {
        if (curMask != mask) {
            SendCmd(tx, "ATCM " + mask, 250);
            curMask = mask;
        }
        if (curFilter != filter) {
            SendCmd(tx, "ATCF " + filter, 250);
            curFilter = filter;
        }
    }

    private static void ReadVoltage(GattCharacteristic tx) {
        string r = SendCmd(tx, "ATRV", 450);
        int vIdx = r.IndexOf('V');
        if (vIdx > 0) {
            string num = "";
            for (int i = vIdx - 1; i >= 0; i--) {
                char c = r[i];
                if ((c >= '0' && c <= '9') || c == '.') num = c + num;
                else if (num.Length > 0) break;
            }
            double val;
            if (double.TryParse(num, NumberStyles.Float, CultureInfo.InvariantCulture, out val) && val > 5 && val < 20) {
                _batteryVoltage = val;
            }
        }
    }

    private static void BlePollingLoop(ulong btAddr) {
        string[] extraExact = new[] { "1F9", "174", "176", "177", "160", "182", "280", "2DE" };
        int extraIdx = 0;
        string[] reqSteerBrake = new[] { "002", "292" };
        string[] reqGearBody = new[] { "421", "60D" };
        string[] reqBrake = new[] { "292" };

        while (_running) {
            BluetoothLEDevice dev = null;
            GattDeviceService svc = null;
            GattCharacteristic rxChar = null;
            GattCharacteristic txChar = null;

            try {
                _bleConnected = false;
                _bleStatus = "Connecting to BLE " + _deviceMac + "...";
                BroadcastState();
                Console.WriteLine("[BLE] " + _bleStatus);

                dev = Await(BluetoothLEDevice.FromBluetoothAddressAsync(btAddr), 10000);
                if (dev == null) throw new Exception("Device not found");
                _deviceName = string.IsNullOrEmpty(dev.Name) ? "KONNWEI" : dev.Name;

                var svcsRes = Await(dev.GetGattServicesAsync(BluetoothCacheMode.Uncached), 10000);
                if (svcsRes.Status != GattCommunicationStatus.Success) throw new Exception("GATT error: " + svcsRes.Status);
                var svcUuid = new Guid("0000fff0-0000-1000-8000-00805f9b34fb");
                foreach (var s in svcsRes.Services) { if (s.Uuid == svcUuid) { svc = s; break; } }
                if (svc == null) throw new Exception("FFF0 service missing");

                var charsRes = Await(svc.GetCharacteristicsAsync(BluetoothCacheMode.Uncached), 10000);
                foreach (var ch in charsRes.Characteristics) {
                    if (ch.Uuid == new Guid("0000fff1-0000-1000-8000-00805f9b34fb")) rxChar = ch;
                    if (ch.Uuid == new Guid("0000fff2-0000-1000-8000-00805f9b34fb")) txChar = ch;
                }
                if (rxChar == null || txChar == null) throw new Exception("FFF1/FFF2 missing");

                rxChar.ValueChanged += OnValueChanged;
                var cccd = Await(rxChar.WriteClientCharacteristicConfigurationDescriptorAsync(
                    GattClientCharacteristicConfigurationDescriptorValue.Notify), 5000);
                if (cccd != GattCommunicationStatus.Success) throw new Exception("Notify failed: " + cccd);

                _bleStatus = "Initializing Infiniti M37 CAN...";
                BroadcastState();

                string z = SendCmd(txChar, "ATZ", 4000);
                if (z.Contains("ELM327")) {
                    int idx = z.IndexOf("ELM327");
                    int end = z.IndexOf('\r', idx);
                    _adapterVersion = (end > idx) ? z.Substring(idx, end - idx).Trim() : "ELM327 v1.5";
                }
                SendCmd(txChar, "ATE0", 800);
                SendCmd(txChar, "ATL0", 800);
                SendCmd(txChar, "ATS0", 800);
                SendCmd(txChar, "ATD0", 800);
                SendCmd(txChar, "ATH1", 800);
                SendCmd(txChar, "ATCAF0", 800);
                SendCmd(txChar, "ATSP6", 800);
                ReadVoltage(txChar);

                _bleConnected = true;
                _bleStatus = "Live CAN Stream Active";
                Console.WriteLine("[BLE] Connected — Infiniti M37 Y51 Telemetry + Diagnostics (" + _adapterVersion + ", " + _batteryVoltage.ToString("F1") + "V)");

                string curMask = "";
                string curFilter = "";

                // Fast initial sweep
                foreach (var sl in new[] { "000", "200", "300", "380", "400", "500", "580", "600", "680" }) {
                    SetMaskFilter(txChar, "780", sl, ref curMask, ref curFilter);
                    StreamBurst(txChar, sl == "500" || sl == "580" ? 230 : 120, null);
                }
                SetMaskFilter(txChar, "4FA", "080", ref curMask, ref curFilter);
                StreamBurst(txChar, 120, null);
                SetMaskFilter(txChar, "7FF", "292", ref curMask, ref curFilter);
                StreamBurst(txChar, 60, reqBrake);
                BroadcastState();

                var rateTimer = Stopwatch.StartNew();
                var slowTimer = Stopwatch.StartNew();
                long baseFrames = _totalFrames;
                long baseRpmFrames = _rpmFrameCount;
                long baseBodyFrames = _bodyFrameCount;
                int slowPhase = 0;

                while (_running) {
                    // Process any queued Diagnostic Scan / Clear / Action / Raw Command cleanly!
                    DiagJob job;
                    while (_diagQueue.TryDequeue(out job)) {
                        try {
                            _bleStatus = job.Kind == "scan" ? "Scanning 8 ECUs for DTCs..."
                                       : job.Kind == "clear" ? "Clearing Fault Codes..."
                                       : "Executing OBD Command...";
                            BroadcastState();

                            if (job.Kind == "scan") job.ResultJson = RunFullDtcScan(txChar);
                            else if (job.Kind == "clear") job.ResultJson = RunClearDtcs(txChar, job.Arg1);
                            else if (job.Kind == "action") job.ResultJson = RunObdAction(txChar, job.Arg1);
                            else if (job.Kind == "raw") job.ResultJson = RunRawDiagCmd(txChar, job.Arg1, job.Arg2, job.UseSession);
                            else job.ResultJson = "{\"ok\":false,\"message\":\"Unknown job\"}";
                        } catch (Exception jex) {
                            job.ResultJson = "{\"ok\":false,\"message\":\"" + JsonEsc(jex.Message) + "\"}";
                            try { RestoreStreamMode(txChar); } catch {}
                        } finally {
                            curMask = "";
                            curFilter = "";
                            _bleStatus = "Live CAN Stream Active";
                            job.Done.Set();
                            BroadcastState();
                        }
                    }

                    _cycleCount++;
                    string mode = _pollMode;

                    if (mode == "turbo") {
                        SetMaskFilter(txChar, "52B", "100", ref curMask, ref curFilter);
                        StreamBurst(txChar, 250, null);

                        SetMaskFilter(txChar, "56F", "002", ref curMask, ref curFilter);
                        StreamBurst(txChar, 110, reqSteerBrake);

                        SetMaskFilter(txChar, "5D3", "401", ref curMask, ref curFilter);
                        StreamBurst(txChar, 165, reqGearBody);

                        if (slowTimer.ElapsedMilliseconds >= 2200) {
                            slowTimer.Restart();
                            if (slowPhase == 0) {
                                ReadVoltage(txChar);
                                SetMaskFilter(txChar, "762", "540", ref curMask, ref curFilter);
                                StreamBurst(txChar, 210, null);
                            } else if (slowPhase == 1) {
                                SetMaskFilter(txChar, "4FA", "080", ref curMask, ref curFilter);
                                StreamBurst(txChar, 110, null);
                            } else {
                                ReadVoltage(txChar);
                                SetMaskFilter(txChar, "780", "500", ref curMask, ref curFilter);
                                StreamBurst(txChar, 190, null);
                            }
                            slowPhase = (slowPhase + 1) % 3;
                        }
                    } else if (mode == "balanced") {
                        SetMaskFilter(txChar, "52B", "100", ref curMask, ref curFilter);
                        StreamBurst(txChar, 200, null);

                        SetMaskFilter(txChar, "56F", "002", ref curMask, ref curFilter);
                        StreamBurst(txChar, 110, reqSteerBrake);

                        SetMaskFilter(txChar, "5D3", "401", ref curMask, ref curFilter);
                        StreamBurst(txChar, 165, reqGearBody);

                        SetMaskFilter(txChar, "4FA", "080", ref curMask, ref curFilter);
                        StreamBurst(txChar, 110, null);

                        if (slowTimer.ElapsedMilliseconds >= 1600) {
                            slowTimer.Restart();
                            if (slowPhase == 0) {
                                ReadVoltage(txChar);
                                SetMaskFilter(txChar, "780", "580", ref curMask, ref curFilter);
                                StreamBurst(txChar, 190, null);
                            } else {
                                SetMaskFilter(txChar, "780", "500", ref curMask, ref curFilter);
                                StreamBurst(txChar, 190, null);
                            }
                            slowPhase = (slowPhase + 1) % 2;
                        }
                    } else {
                        SetMaskFilter(txChar, "52B", "100", ref curMask, ref curFilter);
                        StreamBurst(txChar, 150, null);

                        SetMaskFilter(txChar, "5D3", "401", ref curMask, ref curFilter);
                        StreamBurst(txChar, 155, reqGearBody);

                        string[] allSlices = new[] { "000", "200", "300", "380", "400", "500", "580", "600", "680" };
                        string sl = allSlices[_cycleCount % allSlices.Length];
                        SetMaskFilter(txChar, "780", sl, ref curMask, ref curFilter);
                        StreamBurst(txChar, 140, null);

                        SetMaskFilter(txChar, "7FF", extraExact[extraIdx], ref curMask, ref curFilter);
                        StreamBurst(txChar, 80, new[] { extraExact[extraIdx] });
                        extraIdx = (extraIdx + 1) % extraExact.Length;

                        if (slowTimer.ElapsedMilliseconds >= 2000) {
                            slowTimer.Restart();
                            ReadVoltage(txChar);
                        }
                    }

                    if (rateTimer.ElapsedMilliseconds >= 1000) {
                        double secs = rateTimer.ElapsedMilliseconds / 1000.0;
                        _framesPerSec = (_totalFrames - baseFrames) / secs;
                        _rpmHz = (_rpmFrameCount - baseRpmFrames) / secs;
                        _bodyHz = (_bodyFrameCount - baseBodyFrames) / secs;
                        baseFrames = _totalFrames;
                        baseRpmFrames = _rpmFrameCount;
                        baseBodyFrames = _bodyFrameCount;
                        rateTimer.Restart();
                    }

                    BroadcastState();
                }
            } catch (Exception ex) {
                _bleConnected = false;
                _bleStatus = "Reconnecting (" + ex.Message + ")";
                Console.WriteLine("[BLE ERR] " + ex.Message);
                BroadcastState();
            } finally {
                _liveStreamParse = false;
                if (rxChar != null) {
                    try { rxChar.ValueChanged -= OnValueChanged; } catch {}
                    try { Await(rxChar.WriteClientCharacteristicConfigurationDescriptorAsync(GattClientCharacteristicConfigurationDescriptorValue.None), 1500); } catch {}
                }
                if (svc != null) { try { svc.Dispose(); } catch {} }
                if (dev != null) { try { dev.Dispose(); } catch {} }
            }

            if (_running) Thread.Sleep(2000);
        }
    }

    private static string GetQueryParam(string query, string key) {
        if (string.IsNullOrEmpty(query)) return "";
        foreach (var pair in query.Split('&')) {
            int eq = pair.IndexOf('=');
            if (eq > 0 && pair.Substring(0, eq).Equals(key, StringComparison.OrdinalIgnoreCase)) {
                return Uri.UnescapeDataString(pair.Substring(eq + 1).Replace('+', ' '));
            }
        }
        return "";
    }

    private static string ExecuteDiagJobSync(DiagJob job, int timeoutMs) {
        if (!_bleConnected) return "{\"ok\":false,\"message\":\"BLE adapter not connected.\"}";
        _diagQueue.Enqueue(job);
        if (!job.Done.Wait(timeoutMs)) {
            return "{\"ok\":false,\"message\":\"Diagnostic request timed out.\"}";
        }
        return job.ResultJson ?? "{\"ok\":false,\"message\":\"Empty response\"}";
    }

    private static void HandleHttpClient(TcpClient client) {
        try {
            client.NoDelay = true;
            var ns = client.GetStream();
            var reader = new StreamReader(ns, Encoding.ASCII);
            string reqLine = reader.ReadLine();
            if (string.IsNullOrEmpty(reqLine)) { client.Close(); return; }

            string header;
            while (!string.IsNullOrEmpty(header = reader.ReadLine())) { }

            string[] parts = reqLine.Split(' ');
            string rawPath = parts.Length >= 2 ? parts[1] : "/";
            string path = rawPath;
            string query = "";
            int q = rawPath.IndexOf('?');
            if (q >= 0) {
                path = rawPath.Substring(0, q);
                query = rawPath.Substring(q + 1);
            }

            if (path == "/api/mode") {
                if (query.Contains("turbo")) _pollMode = "turbo";
                else if (query.Contains("balanced")) _pollMode = "balanced";
                else if (query.Contains("all")) _pollMode = "all";
                Console.WriteLine("[MODE] Switched to: " + _pollMode);
                SendHttpResponse(ns, "200 OK", "application/json", Encoding.UTF8.GetBytes("{\"mode\":\"" + _pollMode + "\"}"));
                client.Close();
                BroadcastState();
                return;
            }

            if (path == "/api/diag") {
                SendHttpResponse(ns, "200 OK", "application/json; charset=utf-8", Encoding.UTF8.GetBytes(BuildDiagJson()));
                client.Close();
                return;
            }

            if (path == "/api/diag/scan") {
                string res = ExecuteDiagJobSync(new DiagJob { Kind = "scan" }, 45000);
                SendHttpResponse(ns, "200 OK", "application/json; charset=utf-8", Encoding.UTF8.GetBytes(res));
                client.Close();
                return;
            }

            if (path == "/api/diag/clear") {
                string ecu = GetQueryParam(query, "ecu");
                string res = ExecuteDiagJobSync(new DiagJob { Kind = "clear", Arg1 = ecu }, 35000);
                SendHttpResponse(ns, "200 OK", "application/json; charset=utf-8", Encoding.UTF8.GetBytes(res));
                client.Close();
                return;
            }

            if (path == "/api/action") {
                string name = GetQueryParam(query, "name");
                string res = ExecuteDiagJobSync(new DiagJob { Kind = "action", Arg1 = name }, 12000);
                SendHttpResponse(ns, "200 OK", "application/json; charset=utf-8", Encoding.UTF8.GetBytes(res));
                client.Close();
                return;
            }

            if (path == "/api/diag/raw") {
                string ecu = GetQueryParam(query, "ecu");
                string cmd = GetQueryParam(query, "cmd");
                bool ses = GetQueryParam(query, "ses") == "1";
                string res = ExecuteDiagJobSync(new DiagJob { Kind = "raw", Arg1 = ecu, Arg2 = cmd, UseSession = ses }, 12000);
                SendHttpResponse(ns, "200 OK", "application/json; charset=utf-8", Encoding.UTF8.GetBytes(res));
                client.Close();
                return;
            }

            if (path == "/api/stream") {
                var writer = new StreamWriter(ns, new UTF8Encoding(false)) { NewLine = "\n" };
                writer.Write("HTTP/1.1 200 OK\r\n");
                writer.Write("Content-Type: text/event-stream\r\n");
                writer.Write("Cache-Control: no-cache\r\n");
                writer.Write("Connection: keep-alive\r\n");
                writer.Write("Access-Control-Allow-Origin: *\r\n\r\n");
                writer.Write("data: " + BuildStateJson() + "\n\n");
                writer.Flush();

                int cid = Interlocked.Increment(ref _nextClientId);
                _sseClients[cid] = writer;

                try {
                    byte[] peek = new byte[1];
                    while (_running && client.Connected) {
                        if (client.Client.Poll(500000, SelectMode.SelectRead)) {
                            if (client.Client.Receive(peek, SocketFlags.Peek) == 0) break;
                        }
                    }
                } catch {} finally {
                    StreamWriter removed;
                    _sseClients.TryRemove(cid, out removed);
                    try { writer.Dispose(); } catch {}
                    try { client.Close(); } catch {}
                }
                return;
            }

            if (path == "/api/state") {
                SendHttpResponse(ns, "200 OK", "application/json; charset=utf-8", Encoding.UTF8.GetBytes(BuildStateJson()));
                client.Close();
                return;
            }

            if (path.StartsWith("/assets/")) {
                string rel = path.Substring("/assets/".Length).Replace('/', Path.DirectorySeparatorChar);
                if (rel.Contains("..") || rel.StartsWith("\\") || Path.IsPathRooted(rel)) {
                    SendHttpResponse(ns, "403 Forbidden", "text/plain", Encoding.UTF8.GetBytes("Forbidden"));
                } else {
                    string assetPath = Path.Combine(Path.Combine(_baseDir, "assets"), rel);
                    if (File.Exists(assetPath)) {
                        string mime = rel.EndsWith(".js", StringComparison.OrdinalIgnoreCase) ? "application/javascript; charset=utf-8"
                                    : rel.EndsWith(".json", StringComparison.OrdinalIgnoreCase) ? "application/json; charset=utf-8"
                                    : rel.EndsWith(".css", StringComparison.OrdinalIgnoreCase) ? "text/css; charset=utf-8"
                                    : rel.EndsWith(".png", StringComparison.OrdinalIgnoreCase) ? "image/png"
                                    : rel.EndsWith(".webp", StringComparison.OrdinalIgnoreCase) ? "image/webp"
                                    : (rel.EndsWith(".jpg", StringComparison.OrdinalIgnoreCase) || rel.EndsWith(".jpeg", StringComparison.OrdinalIgnoreCase)) ? "image/jpeg"
                                    : rel.EndsWith(".svg", StringComparison.OrdinalIgnoreCase) ? "image/svg+xml"
                                    : rel.EndsWith(".glb", StringComparison.OrdinalIgnoreCase) ? "model/gltf-binary"
                                    : "application/octet-stream";
                        bool cacheable = rel.EndsWith(".webp", StringComparison.OrdinalIgnoreCase)
                                      || rel.EndsWith(".png", StringComparison.OrdinalIgnoreCase)
                                      || rel.EndsWith(".jpg", StringComparison.OrdinalIgnoreCase)
                                      || rel.EndsWith(".jpeg", StringComparison.OrdinalIgnoreCase)
                                      || rel.EndsWith(".svg", StringComparison.OrdinalIgnoreCase)
                                      || rel.EndsWith(".glb", StringComparison.OrdinalIgnoreCase);
                        SendHttpResponse(ns, "200 OK", mime, File.ReadAllBytes(assetPath), cacheable ? "public, max-age=86400" : "no-cache");
                    } else {
                        SendHttpResponse(ns, "404 Not Found", "text/plain", Encoding.UTF8.GetBytes("Asset not found"));
                    }
                }
                client.Close();
                return;
            }

            if (path == "/favicon.ico") {
                SendHttpResponse(ns, "204 No Content", "image/x-icon", new byte[0], "public, max-age=86400");
                client.Close();
                return;
            }

            if (path == "/" || path == "/index.html") {
                string htmlPath = Path.Combine(_baseDir, "index.html");
                if (File.Exists(htmlPath)) {
                    SendHttpResponse(ns, "200 OK", "text/html; charset=utf-8", File.ReadAllBytes(htmlPath));
                } else {
                    SendHttpResponse(ns, "404 Not Found", "text/html", Encoding.UTF8.GetBytes("<h1>index.html not found</h1>"));
                }
                client.Close();
                return;
            }

            SendHttpResponse(ns, "404 Not Found", "text/plain", Encoding.UTF8.GetBytes("Not Found"));
            client.Close();
        } catch {
            try { client.Close(); } catch {}
        }
    }

    private static void SendHttpResponse(NetworkStream ns, string status, string contentType, byte[] body, string cacheControl = "no-cache") {
        string hdr = "HTTP/1.1 " + status + "\r\n" +
                     "Content-Type: " + contentType + "\r\n" +
                     "Content-Length: " + body.Length + "\r\n" +
                     "Cache-Control: " + cacheControl + "\r\n" +
                     "Access-Control-Allow-Origin: *\r\n" +
                     "Connection: close\r\n\r\n";
        byte[] hdrBytes = Encoding.ASCII.GetBytes(hdr);
        ns.Write(hdrBytes, 0, hdrBytes.Length);
        ns.Write(body, 0, body.Length);
        ns.Flush();
    }

    static int Main(string[] args) {
        int port = 8765;
        ulong btAddr = 0x7BB710071504UL;
        _baseDir = AppDomain.CurrentDomain.BaseDirectory;

        for (int i = 0; i < args.Length; i++) {
            if (args[i] == "--port" && i + 1 < args.Length) int.TryParse(args[++i], out port);
            else if (args[i] == "--mac" && i + 1 < args.Length) {
                string m = args[++i].Replace(":", "").Replace("-", "");
                btAddr = Convert.ToUInt64(m, 16);
                _deviceMac = args[i];
            } else if (args[i] == "--dir" && i + 1 < args.Length) {
                _baseDir = args[++i];
            }
        }

        Console.CancelKeyPress += delegate(object sender, ConsoleCancelEventArgs e) {
            e.Cancel = true;
            _running = false;
            Console.WriteLine("\nShutting down cleanly...");
        };

        var bleThread = new Thread(delegate() { BlePollingLoop(btAddr); }) { IsBackground = true };
        bleThread.Start();

        var listener = new TcpListener(IPAddress.Loopback, port);
        listener.Start();
        Console.WriteLine("=======================================================");
        Console.WriteLine("  2012 Infiniti M37 — Live CAN + CONSULT Diagnostics");
        Console.WriteLine("  Dashboard URL : http://localhost:" + port + "/");
        Console.WriteLine("  DTC Scanner   : /api/diag/scan | /api/diag/clear");
        Console.WriteLine("  OBD Actions   : /api/action?name=lock_doors|...");
        Console.WriteLine("=======================================================");

        try {
            while (_running) {
                if (listener.Pending()) {
                    TcpClient client = listener.AcceptTcpClient();
                    ThreadPool.QueueUserWorkItem(delegate(object o) { HandleHttpClient(client); });
                } else {
                    Thread.Sleep(15);
                }
            }
        } finally {
            listener.Stop();
            bleThread.Join(3000);
        }
        return 0;
    }
}
