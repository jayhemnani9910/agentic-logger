# Optional: saves the exit code, folder and duration of each command, which shell history does not record.
# Add to ~/.bashrc (bash 5 or newer) or ~/.zshrc, then open a new terminal:
#   source /path/to/agentic-logger/shell-hook.sh
# Commands go to a private file that ./capture.sh reads and removes. Nothing is written while capture is
# off or paused, or for commands that start with a space.

if [[ $- == *i* && -z ${__agl_dir-} ]]; then
    __agl_dir="$HOME/.local/share/agentic_logger"

    # Whether capture runs and is not paused; tells it that this shell, $1, has the hook, so it leaves the
    # history alone. Also called when there is nothing to save: history may hold what must not be saved
    __agl_on() {
        local capture started stat n IFS=$' \t\n'
        # The file holds the process id of the capture, which may have been killed without removing it, and when it
        # started, because another program may have that id by now
        read -r capture started < "$__agl_dir/shell/on" && kill -0 "$capture" && [[ ! -e $__agl_dir/paused ]] || return
        if [[ -n $started ]]; then
            read -r stat < "/proc/$capture/stat"
            stat=${stat##*) }
            # One by one: zsh needs a third of a second for all of them in one pattern
            for ((n = 0; n < 19; n++)); do stat=${stat#* }; done
            [[ ${stat%% *} == "$started" ]] || return
        fi
        : >| "$__agl_dir/shell/$1.hook"
    } 2> /dev/null

    # $1 shell, $2 start and $3 end in microseconds, $4 exit code, $5 folder, $6 command
    __agl_write() {
        # With noclobber, zsh refuses to append to a file that is not there yet
        [[ -n ${ZSH_VERSION-} ]] && setopt localoptions clobber
        __agl_on "$1" || return 0
        # The capture process made the folder private; one file per shell, so writes never mix
        printf '%s\0' "$1" "${2:0:13}" "$((${3:0:13} - ${2:0:13}))" "$4" "$5" "$6" >> "$__agl_dir/shell/$1-$$.commands"
    } 2> /dev/null

    if [[ -n ${ZSH_VERSION-} ]]; then
        zmodload zsh/datetime
        __agl_on zsh || :
        autoload -Uz add-zsh-hook
        typeset -g __agl_line= __agl_command= __agl_start= __agl_pwd=
        # Each function starts with zsh's own options, whatever the user has set
        __agl_preexec() {
            emulate -L zsh
            __agl_command=$1
            [[ $__agl_line != ' '* ]] || __agl_command=
            __agl_pwd=$PWD
            __agl_start=${EPOCHREALTIME/[^0-9]/}
            __agl_on zsh || :
        }
        __agl_precmd() {
            local code=$?
            emulate -L zsh
            [[ -n $__agl_command && $__agl_command != ' '* ]] &&
                __agl_write zsh "$__agl_start" "${EPOCHREALTIME/[^0-9]/}" $code "$__agl_pwd" "$__agl_command"
            __agl_command=
        }
        # A command still running when the terminal closes; its exit code is not known
        __agl_exit() {
            # Also called when a ( ) or $( ) inside the command calls exit
            [[ $ZSH_SUBSHELL == 0 ]] || return 0
            emulate -L zsh
            __agl_on zsh || :
            [[ -n $__agl_command && $__agl_command != ' '* && $__agl_command != exit ]] &&
                __agl_write zsh "$__agl_start" "${EPOCHREALTIME/[^0-9]/}" '' "$__agl_pwd" "$__agl_command"
            __agl_command=
        }
    elif [[ -n ${EPOCHREALTIME-} ]]; then
        # Bash 5 or newer
        __agl_on bash || :
        __agl_one=1
        __agl_count=0
        # $1 exit code of the last command, empty when the terminal closed while it ran
        __agl_save() {
            local - i command end=${EPOCHREALTIME/[^0-9]/}
            set +eux
            __agl_on bash
            for ((i = 0; i < __agl_count; i++)); do
                command=${__agl_entry[i]-}
                # The same number and text as before mean history left it out, as with a space in front
                [[ $command != "$__agl_last" ]] || continue
                __agl_last=$command
                command=${command#*$'\t'[* ]}
                [[ -n $command && $command != ' '* ]] || continue
                if ((i + 1 < __agl_count)); then
                    __agl_write bash "${__agl_start[i]}" "${__agl_start[i + 1]}" "${__agl_code[i + 1]}" "${__agl_pwd[i]}" "$command"
                elif [[ $1$command != exit ]]; then
                    __agl_write bash "${__agl_start[i]}" "$end" "$1" "${__agl_pwd[i]}" "$command"
                fi
            done
            __agl_count=0
            __agl_pwd=() __agl_entry=()
        } 2> /dev/null
        # Last at each prompt, as the user's part may read commands of other terminals into the history. By fc and not
        # history, which puts the date in front where HISTTIMEFORMAT is read-only
        __agl_seen() { __agl_last=$(set +o posix; builtin fc -l -0 -0); } 2> /dev/null
        __agl_seen
        __agl_precmd() {
            local code=$?
            __agl_save $code
            return $code
        }
        [[ -n $(trap -p EXIT) ]] || trap '__agl_save ""' EXIT
    fi
fi

# Outside the part above, which runs once, because loading ~/.bashrc or ~/.zshrc again may set these anew
if [[ $- == *i* && -n ${ZSH_VERSION-} ]]; then
    # The line as typed: HIST_REDUCE_BLANKS takes the space in front away before preexec gets it. Set here, or a
    # terminal opened before an update would look for it in vain
    __agl_typed() {
        emulate -L zsh
        __agl_line=$1
    }
    add-zsh-hook zshaddhistory __agl_typed
    add-zsh-hook preexec __agl_preexec
    add-zsh-hook zshexit __agl_exit
    # First, so the exit code is still the command's own
    typeset -ga precmd_functions
    precmd_functions=(__agl_precmd ${precmd_functions[@]:#__agl_precmd})
elif [[ $- == *i* && -n ${BASH_VERSION-} && -n ${EPOCHREALTIME-} ]]; then
    # PS0 is expanded just before each command runs, also for every line of a pasted block, and prints nothing here. It
    # notes the exit code of the command before, the folder, the history entry and the start
    [[ ${PS0-} == *__agl_count* ]] || PS0='${__agl_one:$((__agl_code[__agl_count] = $?, 0))${__agl_one/1*${__agl_pwd[__agl_count]:=$PWD}${__agl_entry[__agl_count]:=$(set +o posix; builtin fc -l -0 -0 2> /dev/null)}/}:0}${__agl_one:$((__agl_start[__agl_count++] = ${EPOCHREALTIME/[^0-9]/}, 0)):0}'"${PS0-}"
    if [[ ${PROMPT_COMMAND[*]-} != *__agl_precmd* ]]; then
        # First, so the exit code is still the command's own; && keeps it, also with set -e. A shell started from this
        # one may not have the functions
        if [[ $BASH_VERSION != 5.0* && $(declare -p PROMPT_COMMAND 2> /dev/null) == 'declare -a'* ]]; then
            PROMPT_COMMAND=('${__agl_dir:+__agl_precmd} && :' "${PROMPT_COMMAND[@]}" '${__agl_dir:+__agl_seen}')
        else
            PROMPT_COMMAND='${__agl_dir:+__agl_precmd} && :'"${PROMPT_COMMAND:+;$PROMPT_COMMAND}"$'\n${__agl_dir:+__agl_seen}'
        fi
    elif [[ ${PROMPT_COMMAND-} != '${__agl_dir:+__agl_precmd}'* && ${PROMPT_COMMAND-} != __bp_precmd_invoke_cmd* ]]; then
        # Loading ~/.bashrc again put something in front. A second one is harmless: the other then has nothing to save.
        # Not where bash-preexec is first, which hands on the exit code and wants to stay there
        PROMPT_COMMAND='${__agl_dir:+__agl_precmd} && :;'$PROMPT_COMMAND
    fi
fi
