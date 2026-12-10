#!/usr/bin/env bash
# Archive Self Sensored with a fresh build number, upload it to App Store Connect and hand it to the owner's
# TestFlight group.
#
#   scripts/testflight_release.sh            release now
#   scripts/testflight_release.sh install    release on the 1st of every month (launchd agent)
#
# TestFlight builds expire after 90 days, so a monthly release keeps the installed app working with no one
# touching it (launchd runs a release missed while the Mac slept at the next wake). Builds come from a throwaway
# worktree at origin/main: work in progress in this checkout is neither shipped nor disturbed. The commit of the
# newest build is kept in $RELEASED; the first release has none, and its What to Test says so.
#
# The build carries the owner's login (scripts/gen_secrets_xcconfig.sh reads ~/.config/voice-in-my-head/self-sensored.env,
# which scripts/set_password.py writes), so the app signs itself in and he never types a password after a reinstall.
# The App Store Connect key is the team's, shared with Voice in My Head: ASC_KEY_ID and ASC_ISSUER_ID come from
# ~/.config/voice-in-my-head/secrets.env, the key from AuthKey_<ASC_KEY_ID>.p8 beside it.
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CONFIG_DIR="$HOME/.config/voice-in-my-head"
SECRETS="$CONFIG_DIR/secrets.env"
LABEL="com.ladvien.selfsensored-testflight"
AGENT="$HOME/Library/LaunchAgents/$LABEL.plist"
LOG="$HOME/Library/Logs/self-sensored-testflight.log"
RELEASE_DAY=1
RELEASE_HOUR=10
# The app talks to the API behind this URL, so a build must not reach his phone while that API is down.
HEALTH_URL="https://health.lolzlab.com/health"
RELEASED="$HOME/.local/state/self-sensored/testflight-released"

install_agent() {
  mkdir -p "$(dirname "$AGENT")" "$(dirname "$LOG")"
  cat > "$AGENT" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>$LABEL</string>
  <key>ProgramArguments</key>
  <array>
    <string>/bin/bash</string>
    <string>$REPO/scripts/testflight_release.sh</string>
  </array>
  <key>EnvironmentVariables</key>
  <dict>
    <key>PATH</key>
    <string>$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin</string>
    <key>HOME</key>
    <string>$HOME</string>
  </dict>
  <key>StartCalendarInterval</key>
  <dict>
    <key>Day</key>
    <integer>$RELEASE_DAY</integer>
    <key>Hour</key>
    <integer>$RELEASE_HOUR</integer>
    <key>Minute</key>
    <integer>0</integer>
  </dict>
  <key>StandardOutPath</key>
  <string>$LOG</string>
  <key>StandardErrorPath</key>
  <string>$LOG</string>
</dict>
</plist>
EOF
  plutil -lint "$AGENT" >/dev/null
  # Replacing an agent that is already loaded: unload it first (exits non-zero when none is loaded).
  launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
  launchctl bootstrap "gui/$(id -u)" "$AGENT"
  echo "installed $AGENT: a release on day $RELEASE_DAY of every month at $RELEASE_HOUR:00, logged to $LOG"
}

release() {
  set -a
  # shellcheck disable=SC1090
  . "$SECRETS"
  set +a
  for key in ASC_KEY_ID ASC_ISSUER_ID; do
    if [ -z "${!key:-}" ]; then
      echo "testflight_release: $key missing from $SECRETS" >&2
      exit 1
    fi
  done
  local p8="$CONFIG_DIR/AuthKey_$ASC_KEY_ID.p8"
  if [ ! -f "$p8" ]; then
    echo "testflight_release: $p8 missing" >&2
    exit 1
  fi
  if ! curl -fsS --max-time 20 -o /dev/null "$HEALTH_URL"; then
    echo "testflight_release: $HEALTH_URL does not answer; refusing to ship an app whose API is down" >&2
    exit 1
  fi

  local build work commit since_args=()
  if [ -s "$RELEASED" ]; then
    since_args=(--since "$(cat "$RELEASED")")
  fi
  build="$(date +%Y%m%d%H%M)"
  work="$(mktemp -d /tmp/selfsensored-release.XXXXXX)"
  # The worktree and its build products are this run's own; nothing else lives there.
  trap 'git -C "$REPO" worktree remove --force "'"$work"'/src" >/dev/null 2>&1; rm -rf "'"$work"'"' EXIT
  echo "$(date '+%F %T') release $build from origin/main"

  git -C "$REPO" fetch --quiet origin main
  commit="$(git -C "$REPO" rev-parse origin/main)"
  git -C "$REPO" worktree add --detach --quiet "$work/src" "$commit"
  local auth=(-allowProvisioningUpdates -authenticationKeyPath "$p8"
              -authenticationKeyID "$ASC_KEY_ID" -authenticationKeyIssuerID "$ASC_ISSUER_ID")

  "$work/src/scripts/gen_secrets_xcconfig.sh"
  cd "$work/src/ios"
  xcodegen generate --quiet
  xcodebuild -project SelfSensored.xcodeproj -scheme SelfSensored -configuration Release \
    -destination 'generic/platform=iOS' -derivedDataPath "$work/DerivedData" \
    -archivePath "$work/SelfSensored.xcarchive" "${auth[@]}" CURRENT_PROJECT_VERSION="$build" archive
  xcodebuild -exportArchive -archivePath "$work/SelfSensored.xcarchive" \
    -exportOptionsPlist ExportOptions.plist -exportPath "$work/export" "${auth[@]}"

  cd "$work/src"
  uv run scripts/asc_testflight.py "$build" ${since_args[@]+"${since_args[@]}"}
  mkdir -p "$(dirname "$RELEASED")"
  echo "$commit" > "$RELEASED"
  echo "$(date '+%F %T') released build $build from $commit"
}

case "${1:-release}" in
  release) release ;;
  install) install_agent ;;
  *) echo "usage: $0 [release|install]" >&2; exit 64 ;;
esac
