import android.content.ClipData;
import android.os.IBinder;
import android.os.Looper;
import java.lang.reflect.Method;

public class SemProbe {
    public static void main(String[] args) throws Exception {
        if (Looper.getMainLooper() == null) Looper.prepareMainLooper();
        Class<?> smClass = Class.forName("android.os.ServiceManager");
        Method getService = smClass.getMethod("getService", String.class);
        IBinder binder = (IBinder) getService.invoke(null, "semclipboard");
        Class<?> stub = Class.forName("android.sec.clipboard.IClipboardService$Stub");
        Object svc = stub.getMethod("asInterface", IBinder.class).invoke(null, binder);
        Method getPrimary = svc.getClass().getMethod("getPrimarySemClip", String.class, int.class);
        for (String pkg : new String[]{"root", "com.android.shell", "android", "com.samsung.android.honeyboard"}) {
            try {
                Object semClip = getPrimary.invoke(svc, pkg, 0);
                System.out.println("sem pkg=" + pkg + " -> " + semClip);
                if (semClip != null) {
                    for (Method m : semClip.getClass().getMethods()) {
                        if (m.getParameterCount() == 0 && (m.getName().contains("Text") || m.getName().contains("Clip") || m.getName().contains("get"))) {
                            try {
                                System.out.println("  " + m.getName() + "() = " + m.invoke(semClip));
                            } catch (Throwable ignored) {}
                        }
                    }
                }
            } catch (Throwable t) {
                System.out.println("sem pkg=" + pkg + " -> ERR=" + t.getCause());
            }
        }
    }
}
