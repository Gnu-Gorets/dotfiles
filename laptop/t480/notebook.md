# T480

Arch Linux setup, recovery and dotfiles notes.

## Terminal and workflow

- `agterm`: Codex/Pi status, split, scratch, Yazi, revdiff and hotkey overlays.
- `zsh`: main shell, aliases, plugins and portable `$HOME` paths.
- `Zellij`: modal keybinds, pane/tab navigation, floating panes and work layout.
- Apps: Yazi, Alacritty, btop, cheat, direnv and fastfetch.
- Helpers: `pacui.sh`, `translate.sh`, `zellij-open.sh`.

## Desktop and apps

- `Qtile`: modular config, autostart, status, power, Bluetooth and Rofi scripts; power menu uses `lockscreen`.
- `i3lock`: X11 locker with ImageMagick dimmed and blurred wallpaper.
- Rofi, Picom, Dunst and Tint2: launcher, compositor, notifications and tray.
- GTK, Kvantum and fontconfig: Qogir theme, Qt theme and fonts.
- Satty and Viewnior: screenshots and image viewing.
- X11 input, MIME associations, wallpapers and Xresources.
- Apps: Neovim, VSCodium, Docker Compose, yay, mpv/SponsorBlock, Forkgram and Parcellite.

## Install and restore

1. Install Arch Linux.
2. Install packages for UHD 630 (`mesa`), VirtualBox, `i3lock`, ImageMagick and Bluetooth.
3. Review [`packages.txt`](packages.txt).
4. Add user to `vboxusers`: `_ usermod -a -G vboxusers $USER`.
5. Restore `etc` and SDDM theme to `/usr/share/sddm/themes`.

## System configuration

### TLP and trim

Enable TLP:

```zsh
_ systemctl enable tlp.service && _ systemctl start tlp.service && _ tlp start
```

Restore `/etc/tlp.d/01-battery.conf`:

```ini
START_CHARGE_THRESH_BAT0=40
STOP_CHARGE_THRESH_BAT0=80
RESTORE_THRESHOLDS_ON_BAT=1
```

Enable trim: `_ systemctl enable fstrim.timer`.

### Makepkg and apps

- Add `!` before `debug` in `OPTIONS` within `/etc/makepkg.conf`; clean `~/.cache/yay` to disable AUR debug packages.
- Set `Hidden=true` in selected desktop files under `/usr/share/applications`.
- Remove unused Rofi shortcuts from `/usr/share/applications`.

### GRUB and SDDM

- Update `/boot/grub/grub.cfg`, `/etc/os-release` and `/etc/lsb-release` for Arch.
- Remove obsolete hooks:

  ```zsh
  _ rm /etc/pacman.d/hooks/{lsb-release.hook,os-release.hook,issue.hook}
  ```

- Restore GRUB and SDDM themes.

### Power management

- Removed `xfce4-power-manager`, `upower` and `xss-lock`.
- Keep TLP as sole low-level power manager.
- Use `systemd-logind` for suspend/resume and hardware keys; ignore lid events and idle actions.
- Disable X11 blanking and DPMS from Qtile `autostart.sh`: `xset s off -dpms`.
- Lock manually with `/usr/local/bin/xflock4` and `~/.bin/lockscreen`.
- Read battery status from `/sys/class/power_supply/BAT0`; keep `brightnessctl` as fallback.

### Lockscreen

- `lockscreen` runs `/usr/bin/i3lock` with `~/.cache/lockscreen/dimblur.png`.
- `lockscreen-update` creates wallpaper from `/usr/share/wall/pixel_sakura.png` at 40% dim and blur level 1.
- Scripts: `bin/.bin/lockscreen`, `bin/.bin/lockscreen-update`; link both into `~/.bin`.
- PAM: `/etc/pam.d/i3lock` and system `pam_faillock` settings.

## User services

```zsh
stow systemd
systemctl --user enable --now ssh-agent.service syncthing.service
```

Services: `ssh-agent.service` and `syncthing.service`.

## Other setup

- Export explicitly installed packages: `yay -Qeq | sort > packages.txt`.

### CLI tools

Go tools:

```zsh
gup export --file="gup.json"
```

uv tools:

```zsh
uv tool list > uv.json
uv tool upgrade --all
uv tool install 'yt-dlp[default]'
```

`uv.json` records installed tools; it does not restore tools or preserve extras. Install `yt-dlp[default]` to include EJS scripts. Keep `nodejs` installed; mpv uses it for YouTube JavaScript challenges through `js-runtimes=node`.

Rust tool:

```zsh
cargo install --git https://github.com/imf4ll/opio.git
```

- Translation: `translate-shell`, `zenity`, `xclip` and `translate.sh`; RU translation: `Ctrl+Super+T`.
- Set TTL and reboot:

  ```zsh
  echo "net.ipv4.ip_default_ttl=65" | _ tee -a /etc/sysctl.d/99-sysctl.conf
  _ reboot
  ```

### Extra HDD permissions

1. Add `/etc/fstab` entry: `UUID=value /path ext4 noatime,rw 0`.
2. Set ownership: `_ chown -R user:group /path`.
3. Set permissions: `_ chmod 775 /path`.

### Tor

Configure Tor bridges: <https://ctlos.github.io/wiki/packages/other-pkg/#мосты-tor>.

## Cleanup

- Remove `ctlos-system.service` user systemd service.
- Delete `~/.bin/multilock.sh`.
- Remove old GTK themes: `_ rm -rf /usr/share/themes/ctlos-*`.
- Remove `GTK_THEME` from `/etc/environment`: `_ sed -i '/GTK_THEME/d' /etc/environment`.
- Remove orphan packages:

  ```zsh
  yay -Qtdq | yay -Rns -
  yay -Qqd | yay -Rsu --print -
  ```

## Dotfiles recovery

```zsh
cd ~/dotfiles/laptop/t480/dotfiles
stow zsh agterm agents zellij qtile git
```

Install other packages as needed. Remove links with `stow -D <package>`. Do not restore secrets, sessions, `node_modules`, caches or backups.
