#!/usr/bin/env bash
# Google Play foreground-service declaration videos (PlayForegroundServiceVideos).
#   play-fgs-videos.sh record <out>    run the instrumented test on the connected
#                                      emulator, then pull its clips and logs
#   play-fgs-videos.sh assemble <out>  join each flow's clips into one MP4
# Run from the Gradle project directory. `record` keeps the test's exit status
# but always pulls whatever was recorded.
set -uo pipefail
mode="${1:?record or assemble}"
out="${2:?output directory}"
mkdir -p "$out"

if [ "$mode" = record ]; then
  runner=-Pandroid.testInstrumentationRunnerArguments
  # Keep the app installed: its service dumps live in its external files dir.
  ./gradlew --no-daemon connectedDebugAndroidTest -Pandroid.injected.androidTest.leaveApksInstalledAfterRun=true \
    "$runner.class=com.voicestudio.mobile.PlayForegroundServiceVideos" \
    "$runner.playFgsVideos=true" "$runner.downloadSmokeModels=true" "$runner.acceptModelLicencesForSmoke=true"
  status=$?
  adb pull /data/local/tmp/fgs-videos "$out/clips" || true
  adb pull /sdcard/Android/data/sh.voicestudio.mobile/files/fgs-videos "$out/logs" || true
  adb logcat -d > "$out/logcat.txt" || true
  exit "$status"
fi

[ "$mode" = assemble ] || { echo "unknown mode $mode" >&2; exit 2; }
# screenrecord writes frames only when the screen changes, so a still ending
# would vanish: each clip is held on its last frame for its wall-clock length
# (the trailing <ms>ms in its name), then the clips are joined in order.
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
status=0
for flow in data-sync media-processing; do
  clips=("$out"/clips/"$flow"-*ms.mp4)
  if [ ! -e "${clips[0]}" ]; then echo "::warning::No $flow clips"; status=1; continue; fi
  : > "$work/$flow.txt"
  i=0
  for clip in "${clips[@]}"; do
    ms="${clip##*-}"; ms="${ms%ms.mp4}"
    seconds="$(awk -v ms="$ms" 'BEGIN { printf "%.3f", ms / 1000 }')"
    part="$work/$flow-$i.mp4"
    ffmpeg -nostdin -loglevel error -y -i "$clip" -an \
      -vf "tpad=stop_mode=clone:stop_duration=$seconds,fps=30,scale=720:-2,format=yuv420p" \
      -t "$seconds" -c:v libx264 -preset medium -crf 20 "$part" || { status=1; continue; }
    echo "file '$part'" >> "$work/$flow.txt"
    i=$((i + 1))
  done
  ffmpeg -nostdin -loglevel error -y -f concat -safe 0 -i "$work/$flow.txt" -c copy -movflags +faststart \
    "$out/voicestudio-fgs-$flow.mp4" || status=1
  echo "$flow: $(ffprobe -v error -show_entries format=duration -of csv=p=0 "$out/voicestudio-fgs-$flow.mp4" 2>/dev/null) s"
done
exit "$status"
