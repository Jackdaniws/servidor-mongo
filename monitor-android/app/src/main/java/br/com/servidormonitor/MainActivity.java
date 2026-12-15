package br.com.servidormonitor;

import android.Manifest;
import android.app.Activity;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.os.Build;
import android.os.Bundle;
import android.view.ViewGroup;
import android.widget.ArrayAdapter;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.Spinner;
import android.widget.TextView;
import androidx.core.content.ContextCompat;
import androidx.work.OneTimeWorkRequest;
import androidx.work.WorkManager;

public class MainActivity extends Activity {
    private TextView status;
    private Spinner interval;
    private static final int[] MINUTES = {1, 2, 5, 10, 15};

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
        root.addView(subtitle);

        TextView label = new TextView(this);
        label.setText("\nIntervalo entre verificações:");
        label.setTextSize(16);
        label.setTextColor(0xFF24343C);
        root.addView(label);

        interval = new Spinner(this);
        String[] options = {"1 minuto", "2 minutos", "5 minutos (recomendado)", "10 minutos", "15 minutos"};
        interval.setAdapter(new ArrayAdapter<>(this, android.R.layout.simple_spinner_dropdown_item, options));
        interval.setSelection(2);
        root.addView(interval, new LinearLayout.LayoutParams(-1, -2));

        status = new TextView(this);
        status.setTextSize(15);
        status.setTextColor(0xFF24343C);
        status.setPadding(0, 24, 0, 24);
        root.addView(status);

        Button start = new Button(this);
        start.setText("Ativar monitoramento");
        root.addView(start, new LinearLayout.LayoutParams(-1, -2));
        start.setOnClickListener(v -> {
            int minutes = MINUTES[interval.getSelectedItemPosition()];
            getSharedPreferences("monitor", MODE_PRIVATE).edit()
                .putInt("interval_minutes", minutes).putBoolean("enabled", true).apply();
            Intent intent = new Intent(this, MonitorService.class).setAction(MonitorService.ACTION_START);
            ContextCompat.startForegroundService(this, intent);
            refresh();
        });

        Button stop = new Button(this);
        stop.setText("Desativar monitoramento");
        root.addView(stop, new LinearLayout.LayoutParams(-1, -2));
        stop.setOnClickListener(v -> {
            stopService(new Intent(this, MonitorService.class));
            getSharedPreferences("monitor", MODE_PRIVATE).edit().putBoolean("enabled", false).apply();
            refresh();
        });

        Button check = new Button(this);
        check.setText("Verificar agora");
        root.addView(check, new LinearLayout.LayoutParams(-1, -2));
        check.setOnClickListener(v -> {
            WorkManager.getInstance(this).enqueue(new OneTimeWorkRequest.Builder(MonitorWorker.class).build());
            status.setText("Verificação solicitada. O resultado chegará em uma notificação.");
        });

        TextView note = new TextView(this);
        note.setText("\nEnquanto ativo, o aplicativo mantém uma notificação permanente. O Android pode encerrar serviços em situações excepcionais; mantenha o app permitido nas configurações de bateria. O monitoramento não garante que o Render gratuito deixe de suspender os servidores.");
        note.setTextSize(13);
        note.setTextColor(0xFF5A6870);
        root.addView(note);

        setContentView(root);
        int saved = getSharedPreferences("monitor", MODE_PRIVATE).getInt("interval_minutes", 5);
        for (int i = 0; i < MINUTES.length; i++) if (MINUTES[i] == saved) interval.setSelection(i);
        refresh();
    }

    private void refresh() {
        boolean active = getSharedPreferences("monitor", MODE_PRIVATE).getBoolean("enabled", false);
        String last = getSharedPreferences("monitor", MODE_PRIVATE).getString("last", "ainda não verificado");
        status.setText((active ? "Monitoramento: ativado." : "Monitoramento: desativado.")
            + "\nÚltimo resultado: " + last);
    }

    @Override protected void onResume() { super.onResume(); if (status != null) refresh(); }
}
