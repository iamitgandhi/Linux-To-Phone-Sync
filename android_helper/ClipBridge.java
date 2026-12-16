import android.content.ClipData;
import android.content.ClipDescription;
import android.os.IBinder;
import android.os.Looper;
import java.io.BufferedReader;
import java.io.InputStreamReader;
import java.lang.reflect.Method;
import java.nio.charset.StandardCharsets;
import java.util.Base64;
import java.util.concurrent.atomic.AtomicReference;

public class ClipBridge {
    private static final String[] PACKAGES = new String[] {
        "com.android.shell",
        "com.samsung.android.honeyboard",
        "android"
    };

    private static Object getClipboardService() throws Exception {
        Class<?> smClass = Class.forName("android.os.ServiceManager");
        Method getService = smClass.getMethod("getService", String.class);
        IBinder binder = (IBinder) getService.invoke(null, "clipboard");
        if (binder == null) {
            throw new IllegalStateException("clipboard binder is null");
        }
        Class<?> stubClass = Class.forName("android.content.IClipboard$Stub");
        Method asInterface = stubClass.getMethod("asInterface", IBinder.class);
        return asInterface.invoke(null, binder);
    }

    public static void main(String[] args) throws Exception {
        if (args.length == 0) {
            System.err.println("Usage: ClipBridge <status|get|set-b64|clear|watch|writer> [pkg]");
            System.exit(1);
        }
        if (Looper.getMainLooper() == null) {
            Looper.prepareMainLooper();
        }
        Object svc = getClipboardService();
        String cmd = args[0];
        String preferredPkg = args.length > 1 ? args[1] : null;

        if ("status".equals(cmd)) {
            Object has = invokeNoClip(svc, "hasPrimaryClip", preferredPkg);
            Object hasText = invokeNoClip(svc, "hasClipboardText", preferredPkg);
            Object src = invokeNoClip(svc, "getPrimaryClipSource", preferredPkg);
            Object desc = invokeNoClip(svc, "getPrimaryClipDescription", preferredPkg);
            System.out.println("hasPrimaryClip=" + has + " hasClipboardText=" + hasText + " source=" + src + " desc=" + desc);
            return;
        }

        if ("get".equals(cmd)) {
            String text = readCurrentText(svc, preferredPkg);
            System.out.println(text == null ? "" : Base64.getEncoder().encodeToString(text.getBytes(StandardCharsets.UTF_8)));
            return;
        }

        if ("set-b64".equals(cmd)) {
            String b64 = new BufferedReader(new InputStreamReader(System.in, StandardCharsets.UTF_8)).readLine();
            if (b64 != null) {
                setFromB64(svc, b64, preferredPkg);
            }
            System.out.println("OK");
            return;
        }

        if ("clear".equals(cmd)) {
            invokeNoClip(svc, "clearPrimaryClip", preferredPkg);
            System.out.println("CLEARED");
            return;
        }

        if ("writer".equals(cmd)) {
            runWriter(svc, preferredPkg);
            return;
        }

        if ("watch".equals(cmd)) {
            runWatcher(svc, preferredPkg);
            return;
        }
    }

    private static boolean isScreenInteractive() {
        try {
            Class<?> smClass = Class.forName("android.os.ServiceManager");
            IBinder binder = (IBinder) smClass.getMethod("getService", String.class).invoke(null, "power");
            if (binder == null) return true;
            Class<?> stubClass = Class.forName("android.os.IPowerManager$Stub");
            Object pm = stubClass.getMethod("asInterface", IBinder.class).invoke(null, binder);
            Object res = pm.getClass().getMethod("isInteractive").invoke(pm);
            return Boolean.TRUE.equals(res);
        } catch (Throwable ignored) {
            return true;
        }
    }

    private static void runWriter(Object svc, String preferredPkg) throws Exception {
        final AtomicReference<String> pendingB64 = new AtomicReference<>(null);
        Thread retryThread = new Thread(() -> {
            while (!Thread.currentThread().isInterrupted()) {
                try {
                    Thread.sleep(1000L);
                    String b64 = pendingB64.get();
                    if (b64 != null && isScreenInteractive()) {
                        setFromB64(svc, b64, preferredPkg);
                        Object has = invokeNoClip(svc, "hasPrimaryClip", preferredPkg);
                        if (Boolean.TRUE.equals(has)) {
                            pendingB64.compareAndSet(b64, null);
                        }
                    }
                } catch (InterruptedException e) {
                    break;
                } catch (Throwable ignored) {
                }
            }
        }, "ClipRetry");
        retryThread.setDaemon(true);
        retryThread.start();

        BufferedReader br = new BufferedReader(new InputStreamReader(System.in, StandardCharsets.UTF_8));
        System.out.println("READY");
        System.out.flush();
        String line;
        while ((line = br.readLine()) != null) {
            line = line.trim();
            if (line.isEmpty()) continue;
            if (line.equals("QUIT")) break;
            if (line.startsWith("SET:")) {
                String b64 = line.substring(4);
                try {
                    setFromB64(svc, b64, preferredPkg);
                    Object has = invokeNoClip(svc, "hasPrimaryClip", preferredPkg);
                    if (Boolean.TRUE.equals(has)) {
                        pendingB64.set(null);
                        System.out.println("OK");
                    } else {
                        pendingB64.set(b64);
                        System.out.println("QUEUED");
                    }
                } catch (Throwable t) {
                    System.out.println("ERR:" + t.getMessage());
                }
                System.out.flush();
            } else if (line.equals("CLEAR")) {
                pendingB64.set(null);
                try {
                    invokeNoClip(svc, "clearPrimaryClip", preferredPkg);
                    System.out.println("OK");
                } catch (Throwable t) {
                    System.out.println("ERR:" + t.getMessage());
                }
                System.out.flush();
            }
        }
        retryThread.interrupt();
    }

    private static void runWatcher(Object svc, String preferredPkg) throws Exception {
        Thread eofWatcher = new Thread(() -> {
            try {
                while (System.in.read() != -1) {
                    // Drain until SSH closes stdin
                }
            } catch (Throwable ignored) {
            }
            System.exit(0);
        }, "StdinEOF");
        eofWatcher.setDaemon(true);
        eofWatcher.start();

        long lastTs = -1L;
        String lastText = null;
        System.out.println("WATCHING");
        System.out.flush();
        while (true) {
            try {
                ClipDescription desc = (ClipDescription) invokeNoClip(svc, "getPrimaryClipDescription", preferredPkg);
                long ts = (desc != null) ? desc.getTimestamp() : -1L;
                if (ts != -1L && ts != lastTs) {
                    lastTs = ts;
                    Object srcObj = invokeNoClip(svc, "getPrimaryClipSource", preferredPkg);
                    String src = (srcObj != null) ? srcObj.toString() : "";
                    if (!"com.android.shell".equals(src)) {
                        String text = readCurrentText(svc, preferredPkg);
                        if (text != null && !text.isEmpty() && !text.equals(lastText)) {
                            lastText = text;
                            String b64 = Base64.getEncoder().encodeToString(text.getBytes(StandardCharsets.UTF_8));
                            System.out.println("CLIP:" + ts + ":" + src + ":" + b64);
                            System.out.flush();
                        }
                    }
                }
            } catch (Throwable t) {
                System.err.println("WATCH_ERR:" + t.getMessage());
            }
            Thread.sleep(500L);
        }
    }

    private static void setFromB64(Object svc, String b64, String preferredPkg) throws Exception {
        String text = new String(Base64.getDecoder().decode(b64.trim()), StandardCharsets.UTF_8);
        ClipData clip = ClipData.newPlainText("SamsungBridge", text);
        invokeSetPrimaryClip(svc, clip, preferredPkg);
    }

    private static String readCurrentText(Object svc, String preferredPkg) {
        ClipData clip = invokeGetPrimaryClip(svc, preferredPkg);
        if (clip == null || clip.getItemCount() == 0) return null;
        ClipData.Item item = clip.getItemAt(0);
        CharSequence cs = item.getText();
        if (cs == null) cs = item.getHtmlText();
        return cs != null ? cs.toString() : null;
    }

    private static Object invokeNoClip(Object svc, String methodName, String preferredPkg) {
        String[] pkgs = preferredPkg != null ? new String[]{preferredPkg} : PACKAGES;
        for (Method m : svc.getClass().getMethods()) {
            if (!m.getName().equals(methodName)) continue;
            Class<?>[] pts = m.getParameterTypes();
            for (String pkg : pkgs) {
                try {
                    Object[] params = buildParams(pts, pkg, null);
                    if (params != null) {
                        return m.invoke(svc, params);
                    }
                } catch (Throwable ignored) {}
            }
        }
        return null;
    }

    private static ClipData invokeGetPrimaryClip(Object svc, String preferredPkg) {
        String[] pkgs = preferredPkg != null ? new String[]{preferredPkg} : PACKAGES;
        for (Method m : svc.getClass().getMethods()) {
            if (!m.getName().equals("getPrimaryClip")) continue;
            Class<?>[] pts = m.getParameterTypes();
            for (String pkg : pkgs) {
                try {
                    Object[] params = buildParams(pts, pkg, null);
                    if (params != null) {
                        ClipData cd = (ClipData) m.invoke(svc, params);
                        if (cd != null) return cd;
                    }
                } catch (Throwable ignored) {}
            }
        }
        return null;
    }

    private static void invokeSetPrimaryClip(Object svc, ClipData clip, String preferredPkg) throws Exception {
        String[] pkgs = preferredPkg != null ? new String[]{preferredPkg} : PACKAGES;
        Throwable lastErr = null;
        for (Method m : svc.getClass().getMethods()) {
            if (!m.getName().equals("setPrimaryClip")) continue;
            Class<?>[] pts = m.getParameterTypes();
            for (String pkg : pkgs) {
                try {
                    Object[] params = buildParams(pts, pkg, clip);
                    if (params != null) {
                        m.invoke(svc, params);
                        return;
                    }
                } catch (Throwable t) {
                    lastErr = t;
                }
            }
        }
        if (lastErr != null) {
            throw new RuntimeException("setPrimaryClip failed: " + lastErr.getCause(), lastErr);
        }
        throw new RuntimeException("No compatible setPrimaryClip found");
    }

    private static Object[] buildParams(Class<?>[] pts, String pkg, ClipData clip) {
        Object[] out = new Object[pts.length];
        int strCount = 0;
        for (int i = 0; i < pts.length; i++) {
            Class<?> p = pts[i];
            if (p == ClipData.class) {
                if (clip == null) return null;
                out[i] = clip;
            } else if (p == String.class) {
                out[i] = (strCount == 0) ? pkg : null;
                strCount++;
            } else if (p == int.class) {
                out[i] = 0;
            } else if (p == boolean.class) {
                out[i] = false;
            } else {
                return null;
            }
        }
        return out;
    }
}
