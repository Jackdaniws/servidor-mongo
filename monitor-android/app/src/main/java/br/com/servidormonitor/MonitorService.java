package br.com.servidormonitor;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.content.pm.ServiceInfo;
import android.os.Build;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import android.os.PowerManager;
import androidx.core.app.NotificationCompat;
import java.net.HttpURLConnection;
import java.net.URL;
import java.time.LocalDateTime;
import java.time.format.DateTimeFormatter;

public class MonitorService extends Service {
    public static final String ACTION_START = "br.com.servidormonitor.START";
    private static final String CHANNEL = "monitor_foreground";
    private static final int NOTIFICATION_ID = 2001;
    private static final String[] URLS = {
        "https://servidor-mongo.onrender.com/",
        "https://servidor-sebo.onrender.com/"
    };
    private static final String[] NAMES = {"Servidor Mongo", "Servidor Sebo"};
    private final Handler handler = new Handler(Looper.getMainLooper());
    private PowerManager.WakeLock wakeLock;
    private boolean running = false;

    private final Runnable cycle = new Runnable() {
        @Override public void run() {
            if (!running) return;
            new Thread(() -> {
                StringBuilder report = new StringBuilder();
                boolean allOk = true;
                for (int i = 0; i < URLS.length; i++) {
                    boolean ok = check(URLS[i]);
                    if (!ok) allOk = false;
                    report.append(NAMES[i]).append(": ").append(ok ? "respondendo" : "sem resposta").append("\n");
                }
                String time = LocalDateTime.now().format(DateTimeFormatter.ofPattern("dd/MM HH:mm:ss"));
                String result = time + " — " + report.toString().trim();
                getSharedPreferences("monitor", MODE_PRIVATE).edit().putString("last", result).apply();
                final boolean allServersOk = allOk;
                final String notificationReport = report.toString().trim();
                handler.post(() -> {
                    if (running) updateNotification(allServersOk ? "Servidores respondendo" : "Atenção: falha de conexão", notificationReport);
                });
            }).start();
            int minutes = getSharedPreferences("monitor", MODE_PRIVATE).getInt("interval_minutes", 5);
            handler.postDelayed(this, minutes * 60_000L);
        }
    };

    @Override public void onCreate() {
        super.onCreate();
        createChannel();
        PowerManager pm = (PowerManager) getSystemService(Context.POWER_SERVICE);
        wakeLock = pm.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "ServidorMonitor:Monitor");
        wakeLock.setReferenceCounted(false);
    }

    @Override public int onStartCommand(Intent intent, int flags, int startId) {
        if (intent != null && ACTION_START.equals(intent.getAction())) {
            if (Build.VERSION.SDK_INT >= 34) {
                startForeground(NOTIFICATION_ID, buildNotification("Monitoramento ativo", "Preparando primeira verificação"),
                    ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE);
            } else {
                startForeground(NOTIFICATION_ID, buildNotification("Monitoramento ativo", "Preparando primeira verificação"));
            }
            running = true;
            if (!wakeLock.isHeld()) wakeLock.acquire();
            handler.removeCallbacks(cycle);
            handler.post(cycle);
        }
        return START_STICKY;
    }

    private boolean check(String address) {
        HttpURLConnection connection = null;
        try {
            connection = (HttpURLConnection) new URL(address).openConnection();
            connection.setRequestMethod("GET");
            connection.setConnectTimeout(10000);
            connection.setReadTimeout(10000);
            connection.setInstanceFollowRedirects(true);
            int code = connection.getResponseCode();
            return code >= 200 && code < 400;
        } catch (Exception e) { return false; }
        finally { if (connection != null) connection.disconnect(); }
    }

    private void createChannel() {
        if (Build.VERSION.SDK_INT >= 26) {
            NotificationChannel channel = new NotificationChannel(CHANNEL, "Monitoramento contínuo", NotificationManager.IMPORTANCE_LOW);
            channel.setDescription("Mostra que o monitoramento dos servidores está ativo");
            getSystemService(NotificationManager.class).createNotificationChannel(channel);
        }
    }

    private Notification buildNotification(String title, String message) {
        Intent open = new Intent(this, MainActivity.class);
        PendingIntent pending = PendingIntent.getActivity(this, 0, open, PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
        return new NotificationCompat.Builder(this, CHANNEL)
            .setSmallIcon(android.R.drawable.stat_notify_sync)
            .setContentTitle(title).setContentText(message)
            .setStyle(new NotificationCompat.BigTextStyle().bigText(message))
            .setContentIntent(pending).setOngoing(true).setOnlyAlertOnce(true)
            .setPriority(NotificationCompat.PRIORITY_LOW).build();
    }

    private void updateNotification(String title, String message) {
        getSystemService(NotificationManager.class).notify(NOTIFICATION_ID, buildNotification(title, message));
    }

    @Override public void onDestroy() {
        running = false;
        handler.removeCallbacksAndMessages(null);
        if (wakeLock != null && wakeLock.isHeld()) wakeLock.release();
        getSharedPreferences("monitor", MODE_PRIVATE).edit().putBoolean("enabled", false).apply();
        super.onDestroy();
    }

    @Override public IBinder onBind(Intent intent) { return null; }
}
