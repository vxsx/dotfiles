#!/bin/bash
# macOS preferences. Safe to run again; run it once more after `brew bundle`,
# so the Dock gets the apps that weren't installed the first time.
#
#   ~/.dotfiles/macos.sh                      on the Mac itself
#   ssh <host> 'bash -s' < ~/.dotfiles/macos.sh   from another Mac
#
# Some changes only show after logging out and back in: key repeat, dark mode,
# input sources.

by_hand=()

# ── Finder ──────────────────────────────────────────────────────────────────
defaults write com.apple.finder ShowStatusBar -bool true          # item count and free space at the bottom
defaults write com.apple.finder AppleShowAllFiles -bool true      # hidden files (⌘⇧. toggles)
defaults write NSGlobalDomain AppleShowAllExtensions -bool true
defaults write com.apple.finder FXPreferredViewStyle -string clmv # column view
defaults write com.apple.finder NewWindowTarget -string PfHm      # new windows open the home folder
defaults write com.apple.finder NewWindowTargetPath -string "file://$HOME/"
defaults write com.apple.finder _FXSortFoldersFirst -bool true
defaults write com.apple.finder ShowExternalHardDrivesOnDesktop -bool false
defaults write com.apple.finder ShowHardDrivesOnDesktop -bool false
defaults write com.apple.finder ShowRemovableMediaOnDesktop -bool false

# ── Dock, Mission Control, desktop ──────────────────────────────────────────
defaults write com.apple.dock autohide -bool true
defaults write com.apple.dock tilesize -int 114
defaults write com.apple.dock show-recents -bool false
defaults write com.apple.dock mru-spaces -bool false               # don't reorder Spaces by recent use
defaults write com.apple.dock expose-group-apps -bool true         # Mission Control groups windows by app
defaults write com.apple.dock wvous-br-corner -int 1               # no bottom-right hot corner
defaults write com.apple.dock wvous-br-modifier -int 0
defaults write com.apple.WindowManager EnableStandardClickToShowDesktop -bool false
defaults write com.apple.WindowManager EnableTiledWindowMargins -bool false

# Dock contents: these apps, whichever are installed, then Downloads as a stack.
tile() {
  printf '<dict><key>tile-data</key><dict><key>file-data</key><dict><key>_CFURLString</key><string>%s</string><key>_CFURLStringType</key><integer>15</integer></dict></dict></dict>' "$1"
}
apps=()
for a in Obsidian Slack Ghostty "Google Chrome" OmniFocus; do
  if [ -d "/Applications/$a.app" ]; then
    apps+=("$(tile "file:///Applications/${a// /%20}.app/")")
  else
    by_hand+=("Dock: $a isn't installed yet; run this script again once it is")
  fi
done
if [ ${#apps[@]} -gt 0 ]; then
  defaults write com.apple.dock persistent-apps -array "${apps[@]}"
else
  defaults write com.apple.dock persistent-apps -array
fi
defaults write com.apple.dock persistent-others -array "<dict><key>tile-data</key><dict><key>arrangement</key><integer>2</integer><key>displayas</key><integer>0</integer><key>file-data</key><dict><key>_CFURLString</key><string>file://$HOME/Downloads/</string><key>_CFURLStringType</key><integer>15</integer></dict><key>file-type</key><integer>2</integer><key>preferreditemsize</key><integer>-1</integer><key>showas</key><integer>1</integer></dict><key>tile-type</key><string>directory-tile</string></dict>"

# ── Keyboard and text ───────────────────────────────────────────────────────
defaults write NSGlobalDomain KeyRepeat -int 5                     # between the slider's two fastest stops
defaults write NSGlobalDomain InitialKeyRepeat -int 25
defaults write NSGlobalDomain ApplePressAndHoldEnabled -bool false # holding a key repeats it, no accent popup
defaults write NSGlobalDomain AppleKeyboardUIMode -int 2           # Tab moves between all controls
defaults write NSGlobalDomain NSAutomaticCapitalizationEnabled -bool false
defaults write NSGlobalDomain NSAutomaticSpellingCorrectionEnabled -bool false
defaults write NSGlobalDomain NSAutomaticInlinePredictionEnabled -bool false

# Input sources: ABC (the default) plus Russian.
if ! defaults read com.apple.HIToolbox AppleEnabledInputSources 2>/dev/null | grep -q '"KeyboardLayout Name" = Russian'; then
  defaults write com.apple.HIToolbox AppleEnabledInputSources -array-add \
    '<dict><key>InputSourceKind</key><string>Keyboard Layout</string><key>KeyboardLayout ID</key><integer>19456</integer><key>KeyboardLayout Name</key><string>Russian</string></dict>'
fi

# Keyboard shortcuts turned off. Arguments: shortcut id, then its key (character,
# key code, modifiers) as System Settings stores it, if it has one.
off() {
  local id=$1 value=""
  shift
  if [ $# -eq 3 ]; then
    value="<key>value</key><dict><key>parameters</key><array><integer>$1</integer><integer>$2</integer><integer>$3</integer></array><key>type</key><string>standard</string></dict>"
  fi
  defaults write com.apple.symbolichotkeys AppleSymbolicHotKeys -dict-add "$id" "<dict><key>enabled</key><false/>$value</dict>"
}
off 15 56 28 1572864        # Accessibility: zoom on/off
off 16
off 17 61 24 1572864        # zoom in
off 18
off 19 45 27 1572864        # zoom out
off 20
off 21 56 28 1835008        # invert colours
off 22
off 23 92 42 1572864        # zoom image smoothing
off 24
off 25 46 47 1835008        # increase contrast
off 26 44 43 1835008        # decrease contrast
off 52 100 2 1572864        # Dock hiding on/off
off 59 65535 96 9437184     # VoiceOver on/off
off 60 32 49 262144         # previous input source (⌃Space)
off 61 32 49 786432         # next input source
off 79 65535 123 8650752    # move left a space (⌃←)
off 80 65535 123 8781824
off 81 65535 124 8650752    # move right a space (⌃→)
off 82 65535 124 8781824
off 118 65535 18 262144     # switch to Desktop 1
off 119 65535 19 262144     # Desktop 2
off 120 65535 20 262144     # Desktop 3
off 160 65535 65535 0       # Launchpad
off 162 65535 96 9961472    # Accessibility controls
off 163 65535 65535 0       # Notification Center
off 164 65535 65535 0
off 176
off 179 65535 65535 0
# Spotlight on ⌃Space instead of ⌘Space; ⌃Space is free because the input
# source shortcuts (60, 61) are off.
defaults write com.apple.symbolichotkeys AppleSymbolicHotKeys -dict-add 64 \
  '<dict><key>enabled</key><true/><key>value</key><dict><key>parameters</key><array><integer>32</integer><integer>49</integer><integer>262144</integer></array><key>type</key><string>standard</string></dict></dict>'
/System/Library/PrivateFrameworks/SystemAdministration.framework/Resources/activateSettings -u 2>/dev/null

# ── Scrolling, mouse, trackpad ──────────────────────────────────────────────
defaults write NSGlobalDomain com.apple.swipescrolldirection -bool false  # natural scrolling off
defaults write NSGlobalDomain AppleShowScrollBars -string Always
defaults write NSGlobalDomain AppleScrollerPagingBehavior -bool true     # click in the scroll bar jumps there
defaults write NSGlobalDomain com.apple.mouse.scaling -float 3
defaults write com.apple.AppleMultitouchMouse MouseButtonMode -string TwoButton   # Magic Mouse right click
defaults write com.apple.driver.AppleBluetoothMultitouch.mouse MouseButtonMode -string TwoButton
defaults write com.apple.AppleMultitouchTrackpad Clicking -bool true                # tap to click
defaults write com.apple.driver.AppleBluetoothMultitouch.trackpad Clicking -bool true
defaults -currentHost write NSGlobalDomain com.apple.mouse.tapBehavior -int 1

# ── Appearance, menu bar, sound, screen saver, screenshots ──────────────────
defaults write NSGlobalDomain AppleInterfaceStyle -string Dark
defaults write com.apple.menuextra.clock ShowDate -int 1
defaults write com.apple.menuextra.clock ShowDayOfWeek -bool true
defaults write com.apple.menuextra.clock ShowAMPM -bool true
defaults -currentHost write com.apple.controlcenter Sound -int 18    # Sound always in the menu bar
defaults write NSGlobalDomain com.apple.sound.beep.feedback -int 1   # play feedback when volume changes
defaults -currentHost write com.apple.screensaver idleTime -int 0    # screen saver never starts
defaults write com.apple.screencapture show-thumbnail -bool false
defaults write com.apple.screencapture showsClicks -bool true
defaults write com.apple.screencapture save-selections -bool false

# ── Accessibility ───────────────────────────────────────────────────────────
# Zoom with ⌃ + scroll. This domain is protected: writing it needs Full Disk
# Access for the terminal, so it often fails.
if ! defaults write com.apple.universalaccess closeViewScrollWheelToggle -bool true 2>/dev/null; then
  by_hand+=("Zoom with Control + scroll: System Settings → Accessibility → Zoom → Use scroll gesture with modifier keys")
fi

killall Finder Dock SystemUIServer ControlCenter 2>/dev/null

by_hand+=("Caps Lock → No Action, per keyboard: System Settings → Keyboard → Keyboard Shortcuts → Modifier Keys")
by_hand+=("Default apps: let Chrome become the default browser on first launch; IINA for video via Get Info → Open with → Change All")
echo "Done. Still by hand:"
printf '  - %s\n' "${by_hand[@]}"
