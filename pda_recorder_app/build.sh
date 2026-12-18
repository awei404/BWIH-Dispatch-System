#!/bin/sh
# 不用 Android Studio / Gradle，直接用官方的 aapt2、javac、d8、apksigner 打包 BWIH 记录器。
# 用法：BUILD_TOOLS=build-tools 目录 ANDROID_JAR=platform-33 的 android.jar sh pda_recorder_app/build.sh
#   需要 JDK 17+；build-tools 和 platform 都从 Google 官方的 Android SDK 仓库下载
# 产出：pda_recorder_app/build/bwih-recorder.apk
set -e

APP_DIR="$(cd "$(dirname "$0")" && pwd)"
BT="${BUILD_TOOLS:?set BUILD_TOOLS to an Android build-tools folder}"
ANDROID_JAR="${ANDROID_JAR:?set ANDROID_JAR to platform-33 android.jar}"
OUT="$APP_DIR/build"
rm -rf "$OUT"
mkdir -p "$OUT/res" "$OUT/gen" "$OUT/classes" "$OUT/dex"

"$BT/aapt2" compile --dir "$APP_DIR/res" -o "$OUT/res/res.zip"
"$BT/aapt2" link -o "$OUT/unsigned.apk" -I "$ANDROID_JAR" \
    --manifest "$APP_DIR/AndroidManifest.xml" --java "$OUT/gen" "$OUT/res/res.zip"

javac -source 8 -target 8 -Xlint:-options -encoding UTF-8 \
    -bootclasspath "$ANDROID_JAR:$BT/core-lambda-stubs.jar" -classpath "$ANDROID_JAR" \
    -d "$OUT/classes" $(find "$APP_DIR/src" "$OUT/gen" -name '*.java')

java -cp "$BT/lib/d8.jar" com.android.tools.r8.D8 --release --min-api 26 \
    --lib "$ANDROID_JAR" --output "$OUT/dex" $(find "$OUT/classes" -name '*.class')

cp "$OUT/unsigned.apk" "$OUT/with-dex.apk"
(cd "$OUT/dex" && zip -q -X "$OUT/with-dex.apk" classes.dex)
# Android 11+ 要求 resources.arsc 不压缩并按 4 字节对齐
"$BT/zipalign" -f -p 4 "$OUT/with-dex.apk" "$OUT/aligned.apk"

# 自签名即可（不上架应用商店）。签名证书放在 build 外面，重新打包后能直接覆盖安装。
KEYSTORE="$APP_DIR/.signing/bwih-recorder.keystore"
if [ ! -f "$KEYSTORE" ]; then
    mkdir -p "$(dirname "$KEYSTORE")"
    keytool -genkeypair -keystore "$KEYSTORE" -storepass bwihrecorder -keypass bwihrecorder \
        -alias bwih -keyalg RSA -keysize 2048 -validity 10000 -dname "CN=BWIH Recorder" >/dev/null 2>&1
fi
java -jar "$BT/lib/apksigner.jar" sign --ks "$KEYSTORE" --ks-pass pass:bwihrecorder \
    --key-pass pass:bwihrecorder --out "$OUT/bwih-recorder.apk" "$OUT/aligned.apk"
java -jar "$BT/lib/apksigner.jar" verify "$OUT/bwih-recorder.apk"
echo "APK: $OUT/bwih-recorder.apk"
