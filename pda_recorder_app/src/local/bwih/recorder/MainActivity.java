package local.bwih.recorder;

import android.app.Activity;
import android.content.Intent;
import android.os.Bundle;
import android.provider.Settings;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.TextView;

import java.io.File;
import java.util.Locale;

/** 打开 App 能看到是否在记录、记了多少；按钮跳到系统的无障碍设置，可以随时关掉。 */
public class MainActivity extends Activity {
    private TextView status;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        LinearLayout layout = new LinearLayout(this);
        layout.setOrientation(LinearLayout.VERTICAL);
        int pad = (int) (24 * getResources().getDisplayMetrics().density);
        layout.setPadding(pad, pad, pad, pad);

        TextView title = new TextView(this);
        title.setText("BWIH 记录器");
        title.setTextSize(22);
        layout.addView(title);

        TextView about = new TextView(this);
        about.setText("\n只记录 GOFO 的页面结构（按钮、输入框、提示文字）和点了哪个按钮，"
                + "用来把 GOFO 的操作做到电脑上的调度系统里。\n\n"
                + "不记密码，输入框只记输入了几个字，不截图，不联网，记录只存在这台 PDA 上。\n");
        layout.addView(about);

        status = new TextView(this);
        status.setTextSize(16);
        layout.addView(status);

        Button settings = new Button(this);
        settings.setText("打开 / 关闭记录（系统无障碍设置）");
        settings.setOnClickListener(v -> startActivity(new Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS)));
        layout.addView(settings);

        setContentView(layout);
    }

    @Override
    protected void onResume() {
        super.onResume();
        File[] files = RecorderService.recordsDir(this).listFiles();
        int count = files == null ? 0 : files.length;
        status.setText(String.format(Locale.CHINA, "\n状态：%s\n记录文件：%d 个，共 %.1f MB\n",
                RecorderService.running ? "正在记录 GOFO" : "未开启",
                count, RecorderService.usedBytes(this) / 1024.0 / 1024.0));
    }
}
