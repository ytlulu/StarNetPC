package com.yt.sockshare;

import android.content.Context;
import android.net.ConnectivityManager;
import android.net.Network;
import android.net.NetworkCapabilities;
import android.net.wifi.WifiInfo;
import android.net.wifi.WifiManager;

import java.util.HashSet;

/**
 * Penjaga WiFi biasa. Dipakai agar HP sumber tidak tersambung ke WiFi mana pun (internet harus lewat
 * data seluler) dan HP penerima mode WPS tidak "aneh" karena ikut tersambung ke WiFi lain.
 *
 * kick() memutus sambungan dan menonaktifkan jaringan itu sementara supaya tidak langsung menyambung
 * ulang. restore() mengaktifkannya kembali saat sesi selesai. Memakai API lama (aplikasi ini
 * targetSdk 28), jadi tetap berfungsi di Android 10/11; di Android baru bisa diabaikan sistem.
 */
public class WifiGuard {
    private static final HashSet<Integer> kicked = new HashSet<Integer>();

    private WifiGuard() {
    }

    /** True bila HP tersambung ke WiFi biasa (bukan grup WiFi Direct). */
    public static boolean staConnected(Context c) {
        try {
            ConnectivityManager m = (ConnectivityManager) c.getSystemService(Context.CONNECTIVITY_SERVICE);
            Network[] ns = m.getAllNetworks();
            for (int i = 0; i < ns.length; i++) {
                NetworkCapabilities nc = m.getNetworkCapabilities(ns[i]);
                if (nc != null && nc.hasTransport(NetworkCapabilities.TRANSPORT_WIFI)) return true;
            }
        } catch (Exception e) {
        }
        return false;
    }

    /** Putuskan WiFi biasa yang sedang tersambung dan cegah menyambung ulang sendiri. */
    @SuppressWarnings("deprecation")
    public static synchronized void kick(Context c) {
        try {
            WifiManager wm = (WifiManager) c.getApplicationContext().getSystemService(Context.WIFI_SERVICE);
            WifiInfo wi = wm.getConnectionInfo();
            int id = (wi != null) ? wi.getNetworkId() : -1;
            if (id != -1) {
                wm.disableNetwork(id);
                kicked.add(Integer.valueOf(id));
            }
            wm.disconnect();
        } catch (Exception e) {
        }
    }

    /** Aktifkan lagi jaringan yang tadi dinonaktifkan oleh kick(). */
    @SuppressWarnings("deprecation")
    public static synchronized void restore(Context c) {
        if (kicked.isEmpty()) return;
        try {
            WifiManager wm = (WifiManager) c.getApplicationContext().getSystemService(Context.WIFI_SERVICE);
            for (Integer id : kicked) wm.enableNetwork(id.intValue(), false);
        } catch (Exception e) {
        }
        kicked.clear();
    }
}
