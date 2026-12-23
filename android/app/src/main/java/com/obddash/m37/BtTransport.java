package com.obddash.m37;

import android.annotation.SuppressLint;
import android.bluetooth.BluetoothAdapter;
import android.bluetooth.BluetoothDevice;
import android.bluetooth.BluetoothGatt;
import android.bluetooth.BluetoothGattCallback;
import android.bluetooth.BluetoothGattCharacteristic;
import android.bluetooth.BluetoothGattDescriptor;
import android.bluetooth.BluetoothGattService;
import android.bluetooth.BluetoothManager;
import android.bluetooth.BluetoothProfile;
import android.bluetooth.BluetoothSocket;
import android.bluetooth.le.BluetoothLeScanner;
import android.bluetooth.le.ScanCallback;
import android.bluetooth.le.ScanResult;
import android.content.Context;
import android.os.Build;
import android.util.Log;

import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.UUID;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;

public interface BtTransport {
    interface DataListener {
        void onData(byte[] bytes);
        void onDisconnected(String reason);
    }

    void write(byte[] data) throws IOException;
    void close();
    boolean isConnected();
    String getTransportName();

    class DeviceEntry {
        public final String mac;
        public final String name;
        public final String kind;
        public final int rssi;

        public DeviceEntry(String mac, String name, String kind, int rssi) {
            this.mac = mac;
            this.name = (name == null || name.isEmpty()) ? "Unknown" : name;
            this.kind = kind;
            this.rssi = rssi;
        }
    }

    // --- Helper: List paired + quick BLE scan ---
    @SuppressLint("MissingPermission")
    static List<DeviceEntry> discoverDevices(Context ctx, int bleScanMs) {
        Map<String, DeviceEntry> map = new LinkedHashMap<>();
        BluetoothManager bm = (BluetoothManager) ctx.getSystemService(Context.BLUETOOTH_SERVICE);
        BluetoothAdapter adapter = (bm != null) ? bm.getAdapter() : null;
        if (adapter == null || !adapter.isEnabled()) return new ArrayList<>();

        try {
            Set<BluetoothDevice> bonded = adapter.getBondedDevices();
            if (bonded != null) {
                for (BluetoothDevice d : bonded) {
                    String mac = d.getAddress();
                    if (mac != null) {
                        map.put(mac.toUpperCase(), new DeviceEntry(mac.toUpperCase(), d.getName(), "Paired", 0));
                    }
                }
            }
        } catch (Throwable ignored) {}

        if (bleScanMs > 0) {
            try {
                BluetoothLeScanner scanner = adapter.getBluetoothLeScanner();
                if (scanner != null) {
                    ScanCallback cb = new ScanCallback() {
                        @Override
                        public void onScanResult(int callbackType, ScanResult result) {
                            BluetoothDevice dev = result.getDevice();
                            if (dev == null || dev.getAddress() == null) return;
                            String mac = dev.getAddress().toUpperCase();
                            String name = dev.getName();
                            if ((name == null || name.isEmpty()) && result.getScanRecord() != null) {
                                name = result.getScanRecord().getDeviceName();
                            }
                            if (name != null && !name.isEmpty()) {
                                synchronized (map) {
                                    map.put(mac, new DeviceEntry(mac, name, "BLE", result.getRssi()));
                                }
                            }
                        }
                    };
                    scanner.startScan(cb);
                    try { Thread.sleep(bleScanMs); } catch (InterruptedException ignored) {}
                    try { scanner.stopScan(cb); } catch (Throwable ignored) {}
                }
            } catch (Throwable ignored) {}
        }
        return new ArrayList<>(map.values());
    }

    // --- BLE GATT Transport (KONNWEI FFF0/FFF1/FFF2 + generic OBD BLE fallback) ---
    @SuppressLint("MissingPermission")
    class BleGattTransport implements BtTransport {
        private static final String TAG = "M37BleGatt";
        private static final UUID UUID_CCCD = UUID.fromString("00002902-0000-1000-8000-00805f9b34fb");
        private static final UUID UUID_FFF0 = UUID.fromString("0000fff0-0000-1000-8000-00805f9b34fb");
        private static final UUID UUID_FFF1 = UUID.fromString("0000fff1-0000-1000-8000-00805f9b34fb");
        private static final UUID UUID_FFF2 = UUID.fromString("0000fff2-0000-1000-8000-00805f9b34fb");

        private BluetoothGatt gatt;
        private BluetoothGattCharacteristic rxChar;
        private BluetoothGattCharacteristic txChar;
        private volatile boolean connected = false;
        private final DataListener listener;
        private final Object writeLock = new Object();

        private final CountDownLatch readyLatch = new CountDownLatch(1);
        private volatile String initError = null;

        public BleGattTransport(Context ctx, String mac, DataListener listener) throws IOException {
            this.listener = listener;
            BluetoothManager bm = (BluetoothManager) ctx.getSystemService(Context.BLUETOOTH_SERVICE);
            BluetoothAdapter adapter = (bm != null) ? bm.getAdapter() : null;
            if (adapter == null || !adapter.isEnabled()) {
                throw new IOException("Bluetooth adapter is OFF");
            }
            BluetoothDevice device = adapter.getRemoteDevice(mac.toUpperCase());

            BluetoothGattCallback cb = new BluetoothGattCallback() {
                @Override
                public void onConnectionStateChange(BluetoothGatt g, int status, int newState) {
                    if (newState == BluetoothProfile.STATE_CONNECTED && status == BluetoothGatt.GATT_SUCCESS) {
                        Log.i(TAG, "BLE connected, requesting high priority & discovering services");
                        try { g.requestConnectionPriority(BluetoothGatt.CONNECTION_PRIORITY_HIGH); } catch (Throwable ignored) {}
                        g.discoverServices();
                    } else if (newState == BluetoothProfile.STATE_DISCONNECTED) {
                        boolean wasConn = connected;
                        connected = false;
                        initError = "BLE disconnected (status=" + status + ")";
                        readyLatch.countDown();
                        if (wasConn && listener != null) listener.onDisconnected(initError);
                    } else {
                        initError = "BLE state error (status=" + status + ")";
                        readyLatch.countDown();
                    }
                }

                @Override
                public void onServicesDiscovered(BluetoothGatt g, int status) {
                    if (status != BluetoothGatt.GATT_SUCCESS) {
                        initError = "Service discovery failed (" + status + ")";
                        readyLatch.countDown();
                        return;
                    }
                    // 1) Prefer KONNWEI FFF0 / FFF1 / FFF2
                    BluetoothGattService svc = g.getService(UUID_FFF0);
                    if (svc != null) {
                        rxChar = svc.getCharacteristic(UUID_FFF1);
                        txChar = svc.getCharacteristic(UUID_FFF2);
                    }
                    // 2) Fallback: scan any custom service with Notify + Write characteristics (e.g. FFE0, 18F0, AE00)
                    if (rxChar == null || txChar == null) {
                        for (BluetoothGattService s : g.getServices()) {
                            String u = s.getUuid().toString().toLowerCase();
                            if (u.startsWith("00001800") || u.startsWith("00001801") || u.startsWith("0000180a")) continue;
                            BluetoothGattCharacteristic candRx = null, candTx = null;
                            for (BluetoothGattCharacteristic c : s.getCharacteristics()) {
                                int p = c.getProperties();
                                if ((p & (BluetoothGattCharacteristic.PROPERTY_NOTIFY | BluetoothGattCharacteristic.PROPERTY_INDICATE)) != 0) {
                                    candRx = c;
                                }
                                if ((p & (BluetoothGattCharacteristic.PROPERTY_WRITE_NO_RESPONSE | BluetoothGattCharacteristic.PROPERTY_WRITE)) != 0) {
                                    candTx = c;
                                }
                            }
                            if (candRx != null && candTx != null) {
                                rxChar = candRx;
                                txChar = candTx;
                                break;
                            }
                        }
                    }

                    if (rxChar == null || txChar == null) {
                        initError = "OBD GATT UART service (FFF0/FFE0) not found";
                        readyLatch.countDown();
                        return;
                    }

                    g.setCharacteristicNotification(rxChar, true);
                    BluetoothGattDescriptor cccd = rxChar.getDescriptor(UUID_CCCD);
                    if (cccd != null) {
                        writeCccd(g, cccd);
                    } else {
                        connected = true;
                        readyLatch.countDown();
                    }
                }

                @Override
                public void onDescriptorWrite(BluetoothGatt g, BluetoothGattDescriptor d, int status) {
                    if (status == BluetoothGatt.GATT_SUCCESS) {
                        connected = true;
                    } else {
                        initError = "CCCD notify enable failed (" + status + ")";
                    }
                    readyLatch.countDown();
                }

                @Override
                @SuppressWarnings("deprecation")
                public void onCharacteristicChanged(BluetoothGatt g, BluetoothGattCharacteristic ch) {
                    if (Build.VERSION.SDK_INT < 33) {
                        byte[] val = ch.getValue();
                        if (val != null && val.length > 0 && listener != null) {
                            listener.onData(val);
                        }
                    }
                }

                @Override
                public void onCharacteristicChanged(BluetoothGatt g, BluetoothGattCharacteristic ch, byte[] value) {
                    if (value != null && value.length > 0 && listener != null) {
                        listener.onData(value);
                    }
                }
            };

            if (Build.VERSION.SDK_INT >= 23) {
                this.gatt = device.connectGatt(ctx, false, cb, BluetoothDevice.TRANSPORT_LE);
            } else {
                this.gatt = device.connectGatt(ctx, false, cb);
            }

            try {
                if (!readyLatch.await(10, TimeUnit.SECONDS)) {
                    close();
                    throw new IOException("BLE connect timed out");
                }
            } catch (InterruptedException e) {
                close();
                throw new IOException("BLE connect interrupted");
            }

            if (!connected) {
                close();
                throw new IOException(initError != null ? initError : "BLE connection failed");
            }
        }

        @SuppressWarnings("deprecation")
        private void writeCccd(BluetoothGatt g, BluetoothGattDescriptor cccd) {
            if (Build.VERSION.SDK_INT >= 33) {
                g.writeDescriptor(cccd, BluetoothGattDescriptor.ENABLE_NOTIFICATION_VALUE);
            } else {
                cccd.setValue(BluetoothGattDescriptor.ENABLE_NOTIFICATION_VALUE);
                g.writeDescriptor(cccd);
            }
        }

        @Override
        @SuppressWarnings("deprecation")
        public void write(byte[] data) throws IOException {
            if (!connected || gatt == null || txChar == null) {
                throw new IOException("BLE not connected");
            }
            synchronized (writeLock) {
                int writeType = ((txChar.getProperties() & BluetoothGattCharacteristic.PROPERTY_WRITE_NO_RESPONSE) != 0)
                        ? BluetoothGattCharacteristic.WRITE_TYPE_NO_RESPONSE
                        : BluetoothGattCharacteristic.WRITE_TYPE_DEFAULT;
                boolean ok;
                if (Build.VERSION.SDK_INT >= 33) {
                    ok = (gatt.writeCharacteristic(txChar, data, writeType) == BluetoothGatt.GATT_SUCCESS);
                } else {
                    txChar.setWriteType(writeType);
                    txChar.setValue(data);
                    ok = gatt.writeCharacteristic(txChar);
                }
                if (!ok) throw new IOException("BLE writeCharacteristic returned false");
            }
        }

        @Override
        public void close() {
            connected = false;
            if (gatt != null) {
                try { gatt.disconnect(); } catch (Throwable ignored) {}
                try { gatt.close(); } catch (Throwable ignored) {}
                gatt = null;
            }
        }

        @Override
        public boolean isConnected() { return connected; }

        @Override
        public String getTransportName() { return "BLE GATT"; }
    }

    // --- Classic Bluetooth SPP RFCOMM Fallback (works on all older ELM327 & head units) ---
    @SuppressLint("MissingPermission")
    class ClassicSppTransport implements BtTransport {
        private static final UUID UUID_SPP = UUID.fromString("00001101-0000-1000-8000-00805F9B34FB");
        private BluetoothSocket socket;
        private OutputStream out;
        private InputStream in;
        private volatile boolean connected = false;
        private Thread readerThread;

        public ClassicSppTransport(Context ctx, String mac, DataListener listener) throws IOException {
            BluetoothManager bm = (BluetoothManager) ctx.getSystemService(Context.BLUETOOTH_SERVICE);
            BluetoothAdapter adapter = (bm != null) ? bm.getAdapter() : null;
            if (adapter == null || !adapter.isEnabled()) {
                throw new IOException("Bluetooth adapter is OFF");
            }
            try { adapter.cancelDiscovery(); } catch (Throwable ignored) {}

            BluetoothDevice device = adapter.getRemoteDevice(mac.toUpperCase());
            try {
                socket = device.createInsecureRfcommSocketToServiceRecord(UUID_SPP);
                socket.connect();
            } catch (IOException firstErr) {
                try { if (socket != null) socket.close(); } catch (Throwable ignored) {}
                socket = device.createRfcommSocketToServiceRecord(UUID_SPP);
                socket.connect();
            }
            out = socket.getOutputStream();
            in = socket.getInputStream();
            connected = true;

            readerThread = new Thread(() -> {
                byte[] buf = new byte[512];
                try {
                    while (connected) {
                        int n = in.read(buf);
                        if (n <= 0) break;
                        byte[] chunk = new byte[n];
                        System.arraycopy(buf, 0, chunk, 0, n);
                        if (listener != null) listener.onData(chunk);
                    }
                } catch (Throwable ignored) {
                } finally {
                    boolean was = connected;
                    connected = false;
                    if (was && listener != null) listener.onDisconnected("SPP stream closed");
                }
            }, "M37SppReader");
            readerThread.setDaemon(true);
            readerThread.start();
        }

        @Override
        public synchronized void write(byte[] data) throws IOException {
            if (!connected || out == null) throw new IOException("SPP not connected");
            out.write(data);
            out.flush();
        }

        @Override
        public void close() {
            connected = false;
            try { if (socket != null) socket.close(); } catch (Throwable ignored) {}
        }

        @Override
        public boolean isConnected() { return connected; }

        @Override
        public String getTransportName() { return "Classic SPP"; }
    }
}
