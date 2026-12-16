#!/usr/bin/env bash
# Build Tap Tester APK không cần Gradle: aapt2 + javac + d8 + zipalign + apksigner từ Android SDK.
#   ./build.sh                 -> build/TapTester.apk
#   ./build.sh install [serial] -> build rồi cài lên máy qua adb
set -euo pipefail
cd "$(dirname "$0")"

SDK="${ANDROID_HOME:-${ANDROID_SDK_ROOT:-/opt/homebrew/share/android-commandlinetools}}"
BT="$SDK/build-tools/$(ls "$SDK/build-tools" | sort -V | tail -1)"
PLATFORM="$SDK/platforms/$(ls "$SDK/platforms" | sort -V | tail -1)/android.jar"
if [ -z "${JAVA_HOME:-}" ]; then
  for j in /opt/homebrew/opt/openjdk/libexec/openjdk.jdk/Contents/Home "$(/usr/libexec/java_home 2>/dev/null || true)"; do
    if [ -n "$j" ] && [ -x "$j/bin/javac" ]; then JAVA_HOME="$j"; break; fi
  done
fi
export JAVA_HOME
export PATH="$JAVA_HOME/bin:$PATH"

MIN_SDK=26
TARGET_SDK=34
VERSION_CODE=1
VERSION_NAME=1.0
OUT=build

rm -rf "$OUT"
mkdir -p "$OUT/gen" "$OUT/classes" "$OUT/dex"

"$BT/aapt2" compile --dir app/src/main/res -o "$OUT/res.zip"
"$BT/aapt2" link -I "$PLATFORM" --manifest app/src/main/AndroidManifest.xml \
  --min-sdk-version $MIN_SDK --target-sdk-version $TARGET_SDK \
  --version-code $VERSION_CODE --version-name $VERSION_NAME \
  --java "$OUT/gen" -o "$OUT/base.apk" "$OUT/res.zip"

find app/src/main/java "$OUT/gen" -name '*.java' > "$OUT/sources.txt"
javac --release 17 -encoding UTF-8 -XDstringConcat=inline -nowarn -Xlint:-options \
  -cp "$PLATFORM" -d "$OUT/classes" @"$OUT/sources.txt"

find "$OUT/classes" -name '*.class' > "$OUT/classes.txt"
"$BT/d8" --lib "$PLATFORM" --min-api $MIN_SDK --release --output "$OUT/dex" @"$OUT/classes.txt"

cp "$OUT/base.apk" "$OUT/unsigned.apk"
(cd "$OUT/dex" && zip -q ../unsigned.apk classes.dex)
"$BT/zipalign" -f -p 4 "$OUT/unsigned.apk" "$OUT/aligned.apk"

KS="${KEYSTORE:-$HOME/.android/debug.keystore}"
if [ ! -f "$KS" ]; then
  mkdir -p "$(dirname "$KS")"
  keytool -genkeypair -keystore "$KS" -storepass android -keypass android -alias androiddebugkey \
    -keyalg RSA -keysize 2048 -validity 10000 -dname "CN=Android Debug,O=Android,C=US"
fi
"$BT/apksigner" sign --ks "$KS" --ks-pass pass:android --key-pass pass:android \
  --out "$OUT/TapTester.apk" "$OUT/aligned.apk"
echo "APK: $PWD/$OUT/TapTester.apk"

if [ "${1:-}" = "install" ]; then
  adb ${2:+-s "$2"} install -r "$OUT/TapTester.apk"
fi
