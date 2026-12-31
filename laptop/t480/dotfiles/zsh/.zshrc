#!/usr/bin/sh

zsh_plugins=~/.zsh_plugins.zsh
zsh_plugins_src=~/.zsh_plugins.txt

regen_plugins(){
    antidote bundle < $zsh_plugins_src > $zsh_plugins
    echo "Antidote plugins file was updated"
}

. ${ZDOTDIR:-~}/.antidote/antidote.zsh
[ ! -e $zsh_plugins_src ] && regen_plugins
[ $zsh_plugins_src -nt $zsh_plugins ] && regen_plugins
if [ -e $zsh_plugins ] && ! grep -oE 'source "[^"]+"' $zsh_plugins | cut -d '"' -f 2 | while IFS= read -r plugin; do
    plugin=${plugin/#\$HOME/$HOME}
    [ -e $plugin ] || exit 1
done; then
    regen_plugins
fi

zstyle ':omz:update' mode disabled

. $zsh_plugins
if [ -e ~/.zsh_aliases.zsh ]; then
  . ~/.zsh_aliases.zsh
fi

zshaddhistory() {
    local command=${1%$'\n'}
    case $command in
        "clear; exec zsh -lc 'PI_OFFLINE=1 pi; exec zsh'"|'antidote update'|'uv tool upgrade --all'|'gup update'|'pi'|'pi update'|'pi update --extensions'|"'/usr/bin/zsh' '-lc' 'PI_OFFLINE=1 pi; exec zsh'"|'fastfetch'|'la'|'ls') return 1 ;;
    esac
    return 0
}
# fzf widgets require terminal input.
if [[ -t 0 && -d /usr/share/fzf ]]; then
    . /usr/share/fzf/key-bindings.zsh
    . /usr/share/fzf/completion.zsh
fi

# >>> agterm agent-status >>>
source "$HOME/.config/agterm/agent-status/shell/integration.sh"
# <<< agterm agent-status <<<
