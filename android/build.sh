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

BUILD_TOOLS_VER="$(ls -1 "$SDK/build-tools" | sort -V | tail -n 1)"
BUILD_TOOLS="$SDK/build-tools/$BUILD_TOOLS_VER"

PLATFORM_JAR="$(ls -1 "$SDK/platforms/android-"*/android.jar | sort -V | tail -n 1)"
ANDROID_JAR="$PLATFORM_JAR"

echo "=== Building InfinitiM37-ObdDash.apk ==="
echo "  SDK         : $SDK"
echo "  Build-Tools : $BUILD_TOOLS_VER"
echo "  Platform    : $(basename "$(dirname "$ANDROID_JAR")")"

# Always keep Android asset index.html synced with root index.html
mkdir -p "$APP_DIR/assets"
cp "$ROOT_DIR/index.html" "$APP_DIR/assets/index.html"

rm -rf "$BUILD_DIR"
mkdir -p "$BUILD_DIR/gen" "$BUILD_DIR/classes" "$BUILD_DIR/dex"

# 1. Compile Android resources
"$BUILD_TOOLS/aapt2" compile --dir "$APP_DIR/res" -o "$BUILD_DIR/res.zip"

# 2. Link resources, manifest & assets into unsigned APK + generate R.java
"$BUILD_TOOLS/aapt2" link \
  -I "$ANDROID_JAR" \
  --manifest "$APP_DIR/AndroidManifest.xml" \
  --java "$BUILD_DIR/gen" \
  -A "$APP_DIR/assets" \
  -o "$BUILD_DIR/app-unsigned.apk" \
  "$BUILD_DIR/res.zip"

# 3. Compile Java sources (Java 8 target with Android bootclasspath for max compatibility)
JAVA_FILES=$(find "$BUILD_DIR/gen" "$APP_DIR/java" -name "*.java")
javac -source 8 -target 8 -bootclasspath "$ANDROID_JAR" -d "$BUILD_DIR/classes" $JAVA_FILES

# 4. Convert .class files to Dalvik bytecode (classes.dex) for Android 7+ (API 24)
CLASS_FILES=$(find "$BUILD_DIR/classes" -name "*.class")
"$BUILD_TOOLS/d8" --min-api 24 --lib "$ANDROID_JAR" --output "$BUILD_DIR/dex" $CLASS_FILES

# 5. Package classes.dex into the APK
zip -j "$BUILD_DIR/app-unsigned.apk" "$BUILD_DIR/dex/classes.dex"

# 6. Align APK for Android 11+ (4-byte alignment)
"$BUILD_TOOLS/zipalign" -f -p 4 "$BUILD_DIR/app-unsigned.apk" "$BUILD_DIR/app-aligned.apk"

# 7. Sign APK (reuses existing keystore if provided, otherwise creates a standard release/debug key)
KEYSTORE="$BUILD_DIR/m37-obddash.keystore"
if [ ! -f "$KEYSTORE" ]; then
  keytool -genkeypair -v \
    -keystore "$KEYSTORE" \
    -storepass android123 \
    -keypass android123 \
    -alias m37obddash \
    -keyalg RSA \
    -keysize 2048 \
    -validity 10000 \
    -dname "CN=Infiniti M37 OBD Dash, OU=Auto, O=OBDDash, L=Local, ST=NA, C=US"
fi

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
