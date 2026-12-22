#!/usr/bin/env bash
# macOS 上一键编译 iOS 原生工程（需要 Xcode + XcodeGen）
#   ./build_ios.sh                先编模拟器版，再尝试真机签名版（需 TEAM_ID）
#   TEAM_ID=ABCDE12345 ./build_ios.sh
#   ./build_ios.sh --sim-only     只编模拟器版（无需任何签名）
set -euo pipefail
cd "$(dirname "$0")"

if ! command -v xcodegen >/dev/null 2>&1; then
  echo "未找到 xcodegen，请先执行: brew install xcodegen"
  exit 1
fi

echo "==> 1/3 生成 Xcode 工程"
xcodegen generate

echo "==> 2/3 编译模拟器版（无需签名）"
xcodebuild -project SecondScreen.xcodeproj -scheme SecondScreen \
  -configuration Debug -sdk iphonesimulator \
  -destination 'generic/platform=iOS Simulator' \
  CODE_SIGNING_ALLOWED=NO build

if [ "${1:-}" = "--sim-only" ]; then
  echo "模拟器版编译完成。"
  exit 0
fi

TEAM_ID="${TEAM_ID:-}"
if [ -z "$TEAM_ID" ]; then
  echo "模拟器版编译完成。"
  echo "要编真机版请指定开发者团队: TEAM_ID=你的TeamID ./build_ios.sh"
  exit 0
fi

echo "==> 3/3 编译真机版（Release，自动签名）"
xcodebuild -project SecondScreen.xcodeproj -scheme SecondScreen \
  -configuration Release -sdk iphoneos \
  -destination 'generic/platform=iOS' \
  -derivedDataPath build \
  DEVELOPMENT_TEAM="$TEAM_ID" \
  -allowProvisioningUpdates build

APP="build/Build/Products/Release-iphoneos/SecondScreen.app"
echo "真机版编译完成: $(pwd)/$APP"
