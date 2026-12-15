package br.com.servidormonitor;

import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.content.Context;
import android.os.Build;
import androidx.core.app.NotificationCompat;
import androidx.work.Worker;
import androidx.work.WorkerParameters;
import java.net.HttpURLConnection;
import java.net.URL;
import java.time.LocalDateTime;
import java.time.format.DateTimeFormatter;

public class MonitorWorker extends Worker {
    private static final String CHANNEL = "monitor_status";
    private static final String[] URLS = {
        "https://servidor-mongo.onrender.com/",
        "https://servidor-sebo.onrender.com/"
    };
    private static final String[] NAMES = {"Servidor Mongo", "Servidor Sebo"};

    public MonitorWorker(Context context, WorkerParameters params) { super(context, params); }

    @Override public Result doWork() {
        StringBuilder report = new StringBuilder();
        boolean allOk = true;
        for (int i = 0; i < URLS.length; i++) {
            boolean ok = check(URLS[i]);
            if (!ok) allOk = false;
            report.append(NAMES[i]).append(": ").append(ok ? "respondendo" : "sem resposta").append("\n");
        }
        String time = LocalDateTime.now().format(DateTimeFormatter.ofPattern("dd/MM HH:mm:ss"));
        String result = time + " — " + report.toString().trim();
        getApplicationContext().getSharedPreferences("monitor", Context.MODE_PRIVATE).edit().putString("last", result).apply();
        notifyStatus(allOk ? "Servidores responderam" : "Atenção: falha de conexão", report.toString());
        return Result.success();
    }

    private boolean check(String address) {
        HttpURLConnection connection = null;
        try {
            connection = (HttpURLConnection) new URL(address).openConnection();
            connection.setRequestMethod("GET");
            connection.setConnectTimeout(12000);
            connection.setReadTimeout(12000);
            connection.setInstanceFollowRedirects(true);
            int code = connection.getResponseCode();
            return code >= 200 && code < 400;
        } catch (Exception e) {
            return false;
        } finally {
            if (connection != null) connection.disconnect();
        }
    }

    private void notifyStatus(String title, String message) {
        Context context = getApplicationContext();
        NotificationManager manager = (NotificationManager) context.getSystemService(Context.NOTIFICATION_SERVICE);
        if (Build.VERSION.SDK_INT >= 26)
            manager.createNotificationChannel(new NotificationChannel(CHANNEL, "Status dos servidores", NotificationManager.IMPORTANCE_DEFAULT));
        NotificationCompat.Builder n = new NotificationCompat.Builder(context, CHANNEL)
            .setSmallIcon(android.R.drawable.stat_notify_sync)
            .setContentTitle(title).setContentText(message.replace("\n", " • "))
            .setStyle(new NotificationCompat.BigTextStyle().bigText(message))
            .setPriority(NotificationCompat.PRIORITY_DEFAULT).setAutoCancel(true);
        manager.notify(1001, n.build());
    }
}
