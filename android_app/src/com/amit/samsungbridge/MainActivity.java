package com.amit.samsungbridge;

import android.app.Activity;
import android.content.ClipData;
import android.content.Intent;
import android.content.SharedPreferences;
import android.database.Cursor;
import android.graphics.Color;
import android.graphics.drawable.GradientDrawable;
import android.net.Uri;
import android.os.Bundle;
import android.provider.OpenableColumns;
import android.view.Gravity;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;

import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.net.URLEncoder;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.List;

public class MainActivity extends Activity {
    private static final int REQ_PICK = 1001;
    private static final String PREFS = "samsung_bridge_prefs";
    private static final String DEFAULT_HOST = "192.168.1.99";
    private static final int DEFAULT_PORT = 8765;

    private EditText hostEdit;
    private EditText portEdit;
    private TextView statusText;

    private int dp(int v) {
        return (int) (v * getResources().getDisplayMetrics().density);
    }

    private GradientDrawable roundedBox(int fillColor, int strokeColor, int radiusDp) {
        GradientDrawable gd = new GradientDrawable();
        gd.setColor(fillColor);
        gd.setCornerRadius(dp(radiusDp));
        if (strokeColor != 0) {
            gd.setStroke(dp(1), strokeColor);
        }
        return gd;
    }

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);

        ScrollView scroll = new ScrollView(this);
        scroll.setFitsSystemWindows(true);
        scroll.setBackgroundColor(Color.parseColor("#0f172a"));

        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setPadding(dp(18), dp(18), dp(18), dp(18));

        // Card container
        LinearLayout card = new LinearLayout(this);
        card.setOrientation(LinearLayout.VERTICAL);
        card.setBackground(roundedBox(Color.parseColor("#1e293b"), Color.parseColor("#334155"), 14));
        card.setPadding(dp(18), dp(18), dp(18), dp(18));

        TextView subtitle = new TextView(this);
        subtitle.setText("Send files to your Linux PC over Wi-Fi");
        subtitle.setTextColor(Color.parseColor("#94a3b8"));
        subtitle.setTextSize(14f);
        card.addView(subtitle);

        SharedPreferences prefs = getSharedPreferences(PREFS, MODE_PRIVATE);

        TextView hostLbl = new TextView(this);
        hostLbl.setText("PC IP Address");
        hostLbl.setTextColor(Color.parseColor("#cbd5e1"));
        hostLbl.setTextSize(13f);
        hostLbl.setPadding(0, dp(16), 0, dp(6));
        card.addView(hostLbl);

        hostEdit = new EditText(this);
        hostEdit.setText(prefs.getString("host", DEFAULT_HOST));
        hostEdit.setTextColor(Color.parseColor("#f8fafc"));
        hostEdit.setBackground(roundedBox(Color.parseColor("#0f172a"), Color.parseColor("#334155"), 10));
        hostEdit.setPadding(dp(12), dp(10), dp(12), dp(10));
        card.addView(hostEdit);

        TextView portLbl = new TextView(this);
        portLbl.setText("PC Receiver Port");
        portLbl.setTextColor(Color.parseColor("#cbd5e1"));
        portLbl.setTextSize(13f);
        portLbl.setPadding(0, dp(14), 0, dp(6));
        card.addView(portLbl);

        portEdit = new EditText(this);
        portEdit.setText(String.valueOf(prefs.getInt("port", DEFAULT_PORT)));
        portEdit.setTextColor(Color.parseColor("#f8fafc"));
        portEdit.setBackground(roundedBox(Color.parseColor("#0f172a"), Color.parseColor("#334155"), 10));
        portEdit.setPadding(dp(12), dp(10), dp(12), dp(10));
        card.addView(portEdit);

        LinearLayout.LayoutParams btnLp = new LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT
        );
        btnLp.topMargin = dp(16);

        Button pickBtn = new Button(this);
        pickBtn.setText("Pick & Send Files to PC");
        pickBtn.setTextColor(Color.WHITE);
        pickBtn.setAllCaps(false);
        pickBtn.setBackground(roundedBox(Color.parseColor("#2563eb"), Color.parseColor("#3b82f6"), 10));
        pickBtn.setLayoutParams(btnLp);
        pickBtn.setOnClickListener(v -> openFilePicker());
        card.addView(pickBtn);

        LinearLayout.LayoutParams secLp = new LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT
        );
        secLp.topMargin = dp(10);

        Button saveBtn = new Button(this);
        saveBtn.setText("Save & Test Connection");
        saveBtn.setTextColor(Color.parseColor("#e2e8f0"));
        saveBtn.setAllCaps(false);
        saveBtn.setBackground(roundedBox(Color.parseColor("#334155"), Color.parseColor("#475569"), 10));
        saveBtn.setLayoutParams(secLp);
        saveBtn.setOnClickListener(v -> {
            savePrefs();
            testConnection();
        });
        card.addView(saveBtn);

        statusText = new TextView(this);
        statusText.setText("Ready. Use Share -> Send to Linux Bridge from any app, or tap the Quick Settings tile.");
        statusText.setTextColor(Color.parseColor("#94a3b8"));
        statusText.setTextSize(13f);
        statusText.setGravity(Gravity.CENTER_HORIZONTAL);
        statusText.setPadding(0, dp(16), 0, 0);
        card.addView(statusText);

        root.addView(card);
        scroll.addView(root);
        setContentView(scroll);
        handleIntent(getIntent());
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        setIntent(intent);
        handleIntent(intent);
    }

    private void savePrefs() {
        String host = hostEdit.getText().toString().trim();
        if (host.isEmpty()) host = DEFAULT_HOST;
        int port = DEFAULT_PORT;
        try {
            port = Integer.parseInt(portEdit.getText().toString().trim());
        } catch (NumberFormatException ignored) {}
        getSharedPreferences(PREFS, MODE_PRIVATE)
            .edit()
            .putString("host", host)
            .putInt("port", port)
            .apply();
    }

    private String getBaseUrl() {
        SharedPreferences prefs = getSharedPreferences(PREFS, MODE_PRIVATE);
        String host = prefs.getString("host", DEFAULT_HOST);
        int port = prefs.getInt("port", DEFAULT_PORT);
        return "http://" + host + ":" + port;
    }

    private void testConnection() {
        statusText.setTextColor(Color.parseColor("#fbbf24"));
        statusText.setText("Testing " + getBaseUrl() + "/ping ...");
        new Thread(() -> {
            try {
                HttpURLConnection conn = (HttpURLConnection) new URL(getBaseUrl() + "/ping").openConnection();
                conn.setConnectTimeout(3000);
                conn.setReadTimeout(3000);
                int code = conn.getResponseCode();
                conn.disconnect();
                runOnUiThread(() -> {
                    statusText.setTextColor(Color.parseColor(code == 200 ? "#34d399" : "#f87171"));
                    statusText.setText(code == 200 ? "Connected to Phone Bridge on PC!" : "HTTP " + code);
                });
            } catch (Exception e) {
                runOnUiThread(() -> {
                    statusText.setTextColor(Color.parseColor("#f87171"));
                    statusText.setText("Connection failed: " + e.getMessage());
                });
            }
        }).start();
    }

    private void openFilePicker() {
        Intent intent = new Intent(Intent.ACTION_OPEN_DOCUMENT);
        intent.addCategory(Intent.CATEGORY_OPENABLE);
        intent.setType("*/*");
        intent.putExtra(Intent.EXTRA_ALLOW_MULTIPLE, true);
        startActivityForResult(intent, REQ_PICK);
    }

    @Override
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        super.onActivityResult(requestCode, resultCode, data);
        if (requestCode == REQ_PICK && resultCode == RESULT_OK && data != null) {
            List<Uri> uris = new ArrayList<>();
            ClipData clip = data.getClipData();
            if (clip != null) {
                for (int i = 0; i < clip.getItemCount(); i++) {
                    uris.add(clip.getItemAt(i).getUri());
                }
            } else if (data.getData() != null) {
                uris.add(data.getData());
            }
            if (!uris.isEmpty()) {
                sendUris(uris, false);
            }
        }
    }

    private void handleIntent(Intent intent) {
        if (intent == null) return;
        String action = intent.getAction();
        if (intent.getBooleanExtra("pick_files", false)) {
            openFilePicker();
            return;
        }
        if (Intent.ACTION_SEND.equals(action)) {
            Uri uri = intent.getParcelableExtra(Intent.EXTRA_STREAM);
            if (uri != null) {
                List<Uri> list = new ArrayList<>();
                list.add(uri);
                sendUris(list, true);
            }
        } else if (Intent.ACTION_SEND_MULTIPLE.equals(action)) {
            ArrayList<Uri> uris = intent.getParcelableArrayListExtra(Intent.EXTRA_STREAM);
            if (uris != null && !uris.isEmpty()) {
                sendUris(uris, true);
            }
        }
    }

    private void sendUris(List<Uri> uris, boolean finishAfter) {
        savePrefs();
        statusText.setTextColor(Color.parseColor("#38bdf8"));
        statusText.setText("Sending " + uris.size() + " file(s) to PC...");
        new Thread(() -> {
            int ok = 0;
            String lastErr = null;
            for (Uri uri : uris) {
                try {
                    uploadUri(uri);
                    ok++;
                } catch (Exception e) {
                    lastErr = e.getMessage();
                }
            }
            int finalOk = ok;
            String finalErr = lastErr;
            runOnUiThread(() -> {
                if (finalErr == null) {
                    String msg = "Sent " + finalOk + " file(s) to PC";
                    statusText.setTextColor(Color.parseColor("#34d399"));
                    statusText.setText(msg);
                    Toast.makeText(this, msg, Toast.LENGTH_SHORT).show();
                    if (finishAfter) finish();
                } else {
                    statusText.setTextColor(Color.parseColor("#f87171"));
                    statusText.setText("Sent " + finalOk + "/" + uris.size() + ". Error: " + finalErr);
                    Toast.makeText(this, "Send error: " + finalErr, Toast.LENGTH_LONG).show();
                }
            });
        }).start();
    }

    private void uploadUri(Uri uri) throws Exception {
        String name = queryFileName(uri);
        long size = queryFileSize(uri);
        HttpURLConnection conn = (HttpURLConnection) new URL(getBaseUrl() + "/upload").openConnection();
        conn.setRequestMethod("POST");
        conn.setDoOutput(true);
        conn.setConnectTimeout(5000);
        conn.setReadTimeout(60000);
        conn.setRequestProperty("X-Filename", URLEncoder.encode(name, StandardCharsets.UTF_8.name()));
        if (size > 0) {
            conn.setFixedLengthStreamingMode(size);
        } else {
            conn.setChunkedStreamingMode(65536);
        }

        try (InputStream in = getContentResolver().openInputStream(uri);
             OutputStream out = conn.getOutputStream()) {
            if (in == null) throw new IllegalStateException("Cannot open URI: " + uri);
            byte[] buf = new byte[65536];
            int n;
            while ((n = in.read(buf)) != -1) {
                out.write(buf, 0, n);
            }
        }
        int code = conn.getResponseCode();
        conn.disconnect();
        if (code != 200) {
            throw new IllegalStateException("HTTP " + code);
        }
    }

    private String queryFileName(Uri uri) {
        try (Cursor c = getContentResolver().query(uri, new String[]{OpenableColumns.DISPLAY_NAME}, null, null, null)) {
            if (c != null && c.moveToFirst()) {
                String n = c.getString(0);
                if (n != null && !n.isEmpty()) return n;
            }
        } catch (Exception ignored) {}
        String last = uri.getLastPathSegment();
        return (last != null && !last.isEmpty()) ? last : "shared_file";
    }

    private long queryFileSize(Uri uri) {
        try (Cursor c = getContentResolver().query(uri, new String[]{OpenableColumns.SIZE}, null, null, null)) {
            if (c != null && c.moveToFirst() && !c.isNull(0)) {
                return c.getLong(0);
            }
        } catch (Exception ignored) {}
        return -1L;
    }
}
