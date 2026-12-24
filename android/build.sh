#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
APP_DIR="$SCRIPT_DIR/app/src/main"
BUILD_DIR="$SCRIPT_DIR/build"
OUT_APK="$ROOT_DIR/InfinitiM37-ObdDash.apk"

# Locate Android SDK
SDK="${ANDROID_HOME:-${ANDROID_SDK_ROOT:-/usr/local/lib/android/sdk}}"
if [ ! -d "$SDK" ]; then
  echo "ERROR: Android SDK not found at $SDK"
  exit 1
fi

# Prefer stable build-tools 34.0.0 (or latest non-rc version)
if [ -d "$SDK/build-tools/34.0.0" ]; then
  BUILD_TOOLS="$SDK/build-tools/34.0.0"
else
  BUILD_TOOLS_VER="$(ls -1 "$SDK/build-tools" | grep -v 'rc' | sort -V | tail -n 1)"
  BUILD_TOOLS="$SDK/build-tools/$BUILD_TOOLS_VER"
fi

# Prefer stable android-34 (compatible with JDK 17 and API 33/34 BLE APIs)
if [ -f "$SDK/platforms/android-34/android.jar" ]; then
  ANDROID_JAR="$SDK/platforms/android-34/android.jar"
elif [ -f "$SDK/platforms/android-35/android.jar" ]; then
  ANDROID_JAR="$SDK/platforms/android-35/android.jar"
else
  ANDROID_JAR="$(ls -1 "$SDK/platforms/android-"*/android.jar | sort -V | tail -n 1)"
fi

echo "=== Building InfinitiM37-ObdDash.apk ==="
echo "  SDK         : $SDK"
echo "  Build-Tools : $(basename "$BUILD_TOOLS")"
echo "  Platform    : $(basename "$(dirname "$ANDROID_JAR")")"
java -version
javac -version

# Always keep Android assets cleanly synced with root index.html & runtime assets (no stale sprites/oldSprites!)
rm -rf "$APP_DIR/assets/sprites" "$APP_DIR/assets/oldSprites"
mkdir -p "$APP_DIR/assets/sprites"
cp "$ROOT_DIR/index.html" "$APP_DIR/assets/index.html"
for f in m37_sprites.js m37_3d.js headunit_theme.css headunit_swipe.js three.min.js GLTFLoader.js m37_steering_wheel.png infiniti_m37_y51.glb; do
  if [ -f "$ROOT_DIR/assets/$f" ]; then
    cp -f "$ROOT_DIR/assets/$f" "$APP_DIR/assets/$f"
  fi
done
if [ -d "$ROOT_DIR/assets/sprites" ]; then
  shopt -s nullglob
  for sp in "$ROOT_DIR/assets/sprites/"*.webp "$ROOT_DIR/assets/sprites/"*.png "$ROOT_DIR/assets/sprites/manifest.json"; do
    cp -f "$sp" "$APP_DIR/assets/sprites/"
  done
  shopt -u nullglob
fi

rm -rf "$BUILD_DIR"
mkdir -p "$BUILD_DIR/gen" "$BUILD_DIR/classes" "$BUILD_DIR/dex"

# 1. Compile Android resources
echo "[1/7] aapt2 compile..."
"$BUILD_TOOLS/aapt2" compile --dir "$APP_DIR/res" -o "$BUILD_DIR/res.zip"

# 2. Link resources, manifest & assets into unsigned APK + generate R.java
echo "[2/7] aapt2 link..."
"$BUILD_TOOLS/aapt2" link \
  -I "$ANDROID_JAR" \
  --manifest "$APP_DIR/AndroidManifest.xml" \
  --java "$BUILD_DIR/gen" \
  -A "$APP_DIR/assets" \
  -o "$BUILD_DIR/app-unsigned.apk" \
  "$BUILD_DIR/res.zip"

# 3. Compile Java sources (JDK 17 -> Java 11 bytecode against android.jar)
echo "[3/7] javac..."
find "$BUILD_DIR/gen" "$APP_DIR/java" -name "*.java" > "$BUILD_DIR/sources.txt"
javac -source 11 -target 11 -classpath "$ANDROID_JAR" -d "$BUILD_DIR/classes" @"$BUILD_DIR/sources.txt"

# 4. Convert .class files to Dalvik bytecode (classes.dex) for Android 7+ (API 24)
echo "[4/7] d8..."
find "$BUILD_DIR/classes" -name "*.class" -print0 | xargs -0 "$BUILD_TOOLS/d8" --min-api 24 --lib "$ANDROID_JAR" --output "$BUILD_DIR/dex"

# 5. Package classes.dex into the APK
echo "[5/7] zip classes.dex..."
zip -j "$BUILD_DIR/app-unsigned.apk" "$BUILD_DIR/dex/classes.dex"

# 6. Align APK for Android 11+ (4-byte alignment)
echo "[6/7] zipalign..."
"$BUILD_TOOLS/zipalign" -f -p 4 "$BUILD_DIR/app-unsigned.apk" "$BUILD_DIR/app-aligned.apk"

# 7. Sign APK
echo "[7/7] keytool & apksigner..."
KEYSTORE="$BUILD_DIR/m37-obddash.keystore"
keytool -genkeypair -noprompt \
  -keystore "$KEYSTORE" \
  -storepass android123 \
  -keypass android123 \
  -alias m37obddash \
  -keyalg RSA \
  -keysize 2048 \
  -validity 10000 \
  -dname "CN=Infiniti M37 OBD Dash, OU=Auto, O=OBDDash, L=Local, ST=NA, C=US"

"$BUILD_TOOLS/apksigner" sign \
  --ks "$KEYSTORE" \
  --ks-pass pass:android123 \
  --key-pass pass:android123 \
  --ks-key-alias m37obddash \
  --out "$OUT_APK" \
  "$BUILD_DIR/app-aligned.apk"

"$BUILD_TOOLS/apksigner" verify --verbose "$OUT_APK"
ls -lh "$OUT_APK"
echo "=== SUCCESS: $OUT_APK ==="
