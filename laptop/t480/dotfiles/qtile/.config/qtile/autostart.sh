#!/bin/sh

run() {
    if ! pgrep -x "$1" >/dev/null; then
        "$@" >/dev/null 2>&1 &
    fi
}

# Cursor and keyboard layout
xsetroot -cursor_name left_ptr &
setxkbmap -option '' -layout us,ru -option "grp:alt_shift_toggle,grp_led:scroll" &
xmodmap -e "keycode 164 = NoSymbol" &

# Disable screen blanking, power saving, and X11 bell
xset s off -dpms &
xset b off &

# Ensure preferred resolution for the currently connected display.
PRIMARY_OUTPUT="$(xrandr --query | awk '/ connected primary/{print $1; exit}')"
[ -z "$PRIMARY_OUTPUT" ] && PRIMARY_OUTPUT="$(xrandr --query | awk '/ connected/{print $1; exit}')"
if [ -n "$PRIMARY_OUTPUT" ]; then
    xrandr --output "$PRIMARY_OUTPUT" --auto &
fi

# Background and compositor
# Restore wallpaper from the last `feh --bg-*` call.
if [ -x "$HOME/.fehbg" ]; then
    "$HOME/.fehbg" &
fi
picom -b --config "$HOME/.config/picom.conf" &

# Apply Xresources (replaces xsettingsd)
xrdb -merge "$HOME/.Xresources" &

# Daemons and services
run dunst
/usr/lib/polkit-gnome/polkit-gnome-authentication-agent-1 &
gnome-keyring-daemon --start --components=pkcs11 &

# Tray applets
run nm-applet
run udiskie -t
gsettings set org.gnome.desktop.interface color-scheme 'prefer-dark' &


# Qtile Systray widget hosts tray icons.
run copyq
