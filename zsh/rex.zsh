# Powerlevel10k shows user@host only over ssh, and a Rex shell is a child of the
# Rex server, so it never has SSH_*. Tell it the shell is remote while a Rex app
# on another machine is attached to this pane's session. Checked on every prompt,
# since a pane outlives the app that opened it.
if [[ $TERM_PROGRAM == rex && -n $REX_BLOCK && -z $SSH_CONNECTION ]]; then
    function _rex_remote_precmd() {
        local clients line label
        clients=$(rex client ls -s "$REX_BLOCK" --json --autostart=false --timeout 1s 2>/dev/null) || return 0

        local -i remote=0
        for line in ${(M)${(f)clients}:#*\"label\":*}; do
            label=${${line#*: \"}%\"*}
            [[ ${label:l} == ${(L)${(%):-%m}} ]] || remote=1
        done
        [[ $P9K_SSH == $remote ]] && return 0
        typeset -gix P9K_SSH=$remote
        # p10k.zsh disables hot reload, so p10k would keep drawing the old state
        (( ! $+functions[p10k] )) || p10k reload
    }

    autoload -Uz add-zsh-hook
    add-zsh-hook precmd _rex_remote_precmd
fi
