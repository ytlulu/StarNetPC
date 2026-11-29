package com.yt.sockshare;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.net.NetworkInfo;
import android.net.wifi.WpsInfo;
import android.net.wifi.p2p.WifiP2pConfig;
import android.net.wifi.p2p.WifiP2pDevice;
import android.net.wifi.p2p.WifiP2pDeviceList;
import android.net.wifi.p2p.WifiP2pInfo;
import android.net.wifi.p2p.WifiP2pManager;
import android.os.Handler;
import android.os.Looper;

/**
 * Sambung ke HP sumber lewat WiFi Direct + WPS (tombol/PBC), tanpa perlu nama & password WiFi.
 * Dipakai di HP penerima saat WiFi "DIRECT-SS-..." tidak muncul di daftar WiFi biasa
 * (mis. HP sumber Android 11 -> penerima Android 9). Semua callback jalan di main thread.
 *
 * Catatan: HP sumber biasanya menampilkan dialog "undangan" sistem; tekan Terima/Accept.
 */
public class WpsLink {
    public interface Listener {
        void onStatus(String s);

        void onConnected(String goHost);

        void onFailed(String why);
    }

    private static final long TIMEOUT_MS = 45000;

    private final Context ctx;
    private final Listener lis;
    private final Handler hd = new Handler(Looper.getMainLooper());
    private WifiP2pManager mgr;
    private WifiP2pManager.Channel ch;
    private BroadcastReceiver rx;
    private boolean active = false;
    private boolean connecting = false;

    public WpsLink(Context c, Listener l) {
        ctx = c;
        lis = l;
    }

    public boolean isActive() {
        return active;
    }

    public void start() {
        if (active) return;
        try {
            mgr = (WifiP2pManager) ctx.getSystemService(Context.WIFI_P2P_SERVICE);
            if (mgr == null) {
                lis.onFailed("HP ini tidak mendukung WiFi Direct.");
                return;
            }
            ch = mgr.initialize(ctx, Looper.getMainLooper(), null);
            active = true;
            connecting = false;

            rx = new BroadcastReceiver() {
                public void onReceive(Context c, Intent i) {
                    if (!active) return;
                    String a = i.getAction();
                    if (WifiP2pManager.WIFI_P2P_PEERS_CHANGED_ACTION.equals(a)) {
                        mgr.requestPeers(ch, new WifiP2pManager.PeerListListener() {
                            public void onPeersAvailable(WifiP2pDeviceList list) {
                                pick(list);
                            }
                        });
                    } else if (WifiP2pManager.WIFI_P2P_CONNECTION_CHANGED_ACTION.equals(a)) {
                        NetworkInfo ni = (NetworkInfo) i.getParcelableExtra(WifiP2pManager.EXTRA_NETWORK_INFO);
                        if (ni != null && ni.isConnected()) {
                            mgr.requestConnectionInfo(ch, new WifiP2pManager.ConnectionInfoListener() {
                                public void onConnectionInfoAvailable(WifiP2pInfo info) {
                                    if (active && info != null && info.groupFormed && !info.isGroupOwner
                                            && info.groupOwnerAddress != null) {
                                        success(info.groupOwnerAddress.getHostAddress());
                                    }
                                }
                            });
                        }
                    }
                }
            };
            IntentFilter f = new IntentFilter();
            f.addAction(WifiP2pManager.WIFI_P2P_PEERS_CHANGED_ACTION);
            f.addAction(WifiP2pManager.WIFI_P2P_CONNECTION_CHANGED_ACTION);
            ctx.registerReceiver(rx, f);

            lis.onStatus("Mencari HP sumber (WiFi Direct)...");
            mgr.discoverPeers(ch, new WifiP2pManager.ActionListener() {
                public void onSuccess() {
                }

                public void onFailure(int r) {
                    fail("Pencarian WiFi Direct gagal (kode " + r + "). Nyalakan WiFi dan Lokasi, lalu coba lagi.");
                }
            });
            hd.postDelayed(new Runnable() {
                public void run() {
                    if (active) {
                        fail("HP sumber tidak ketemu. Pastikan 'MULAI BAGIKAN' sudah aktif di HP sumber, "
                                + "dan terima undangan bila muncul di sana.");
                    }
                }
            }, TIMEOUT_MS);
        } catch (Exception e) {
            fail("WPS: " + e.getMessage());
        }
    }

    private void pick(WifiP2pDeviceList list) {
        if (!active || connecting || list == null) return;
        WifiP2pDevice best = null;
        for (WifiP2pDevice d : list.getDeviceList()) {
            if (d.isGroupOwner()) {
                best = d;
                break;
            }
        }
        if (best == null) {
            lis.onStatus("Belum ketemu HP sumber...");
            return;
        }
        connecting = true;
        WifiP2pConfig cfg = new WifiP2pConfig();
        cfg.deviceAddress = best.deviceAddress;
        cfg.wps.setup = WpsInfo.PBC;
        cfg.groupOwnerIntent = 0; // HP penerima selalu jadi klien
        lis.onStatus("Menyambung ke " + best.deviceName + " (WPS)... terima undangan di HP sumber.");
        mgr.connect(ch, cfg, new WifiP2pManager.ActionListener() {
            public void onSuccess() {
            }

            public void onFailure(int r) {
                connecting = false;
                fail("Sambung WPS gagal (kode " + r + "). Coba lagi.");
            }
        });
    }

    private void success(String host) {
        if (!active) return;
        stop(false);
        lis.onConnected(host);
    }

    private void fail(String why) {
        if (!active) {
            lis.onFailed(why);
            return;
        }
        stop(true);
        lis.onFailed(why);
    }

    /** Hentikan pencarian. removeGroup = true juga memutus koneksi WiFi Direct. */
    public void stop(boolean removeGroup) {
        active = false;
        connecting = false;
        hd.removeCallbacksAndMessages(null);
        try {
            if (rx != null) ctx.unregisterReceiver(rx);
        } catch (Exception e) {
        }
        rx = null;
        try {
            if (mgr != null && ch != null) {
                mgr.stopPeerDiscovery(ch, null);
                if (removeGroup) {
                    mgr.cancelConnect(ch, null);
                    mgr.removeGroup(ch, null);
                }
            }
        } catch (Exception e) {
        }
    }

    /** Putuskan koneksi WiFi Direct (dipanggil saat STOP CONNECT). */
    public void disconnect() {
        stop(true);
    }
}
