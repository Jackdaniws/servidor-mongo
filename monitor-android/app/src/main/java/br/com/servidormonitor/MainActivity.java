package br.com.servidormonitor;

import android.Manifest;
import android.app.Activity;
import android.app.AlertDialog;
import android.content.pm.PackageManager;
import android.os.Build;
import android.os.Bundle;
import android.view.Gravity;
import android.view.ViewGroup;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.TextView;
import androidx.work.Constraints;
import androidx.work.ExistingPeriodicWorkPolicy;
import androidx.work.NetworkType;
import androidx.work.PeriodicWorkRequest;
import androidx.work.WorkManager;
import java.util.concurrent.TimeUnit;

public class MainActivity extends Activity {
    private TextView status;
    private static final String WORK = "monitor-servidores";

    @Override public void onCreate(Bundle b) {
        super.onCreate(b);
        if (Build.VERSION.SDK_INT >= 33 && checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED)
            requestPermissions(new String[]{Manifest.permission.POST_NOTIFICATIONS}, 10);

        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setPadding(40, 48, 40, 40);
        root.setBackgroundColor(0xFFF5F7FA);

        TextView title = new TextView(this);
        title.setText("Servidor Monitor");
        title.setTextSize(27);
        title.setTextColor(0xFF183746);
        root.addView(title);

        TextView subtitle = new TextView(this);
        subtitle.setText("Acompanhamento dos seus serviços Render");
        subtitle.setTextSize(15);
        subtitle.setTextColor(0xFF52636B);
        LinearLayout.LayoutParams sp = new LinearLayout.LayoutParams(-1, -2);
        sp.bottomMargin = 28;
        root.addView(subtitle, sp);

        status = new TextView(this);
        status.setTextSize(16);
        status.setTextColor(0xFF24343C);
        status.setPadding(0, 12, 0, 28);
        root.addView(status);

        Button start = new Button(this);
        start.setText("Ativar verificações automáticas");
        root.addView(start, new LinearLayout.LayoutParams(-1, -2));
        start.setOnClickListener(v -> schedule());

        Button stop = new Button(this);
        stop.setText("Desativar verificações");
        root.addView(stop, new LinearLayout.LayoutParams(-1, -2));
        stop.setOnClickListener(v -> {
            WorkManager.getInstance(this).cancelUniqueWork(WORK);
            refresh();
        });

        Button check = new Button(this);
        check.setText("Verificar agora");
        root.addView(check, new LinearLayout.LayoutParams(-1, -2));
        check.setOnClickListener(v -> {
            WorkManager.getInstance(this).enqueue(
                new androidx.work.OneTimeWorkRequest.Builder(MonitorWorker.class).build());
            status.setText("Verificação solicitada. Confira a notificação em instantes.");
        });

        TextView note = new TextView(this);
        note.setText("\nO Android agenda verificações em segundo plano com intervalo mínimo de 15 minutos. O horário pode variar conforme bateria e uso do aparelho. O Render pode continuar suspendendo serviços gratuitos; este app não garante que eles permaneçam acordados.");
        note.setTextSize(13);
        note.setTextColor(0xFF5A6870);
        root.addView(note);
        setContentView(root);
        refresh();
    }

    private void schedule() {
        Constraints c = new Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build();
        PeriodicWorkRequest request = new PeriodicWorkRequest.Builder(MonitorWorker.class, 15, TimeUnit.MINUTES)
            .setConstraints(c).build();
        WorkManager.getInstance(this).enqueueUniquePeriodicWork(WORK, ExistingPeriodicWorkPolicy.UPDATE, request);
        status.setText("Verificações automáticas ativadas. O Android fará tentativas periódicas.");
    }

    private void refresh() {
        WorkManager.getInstance(this).getWorkInfosForUniqueWorkLiveData(WORK).observe(this, infos -> {
            boolean active = infos != null && !infos.isEmpty();
            status.setText(active ? "Monitoramento automático: agendado.\nÚltimo resultado: " +
                getSharedPreferences("monitor", MODE_PRIVATE).getString("last", "ainda não verificado")
                : "Monitoramento automático: desativado.\nÚltimo resultado: " +
                getSharedPreferences("monitor", MODE_PRIVATE).getString("last", "ainda não verificado"));
        });
    }
}
