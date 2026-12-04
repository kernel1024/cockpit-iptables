'use strict';

// A lightweight Bash lexer for display only. Never interprets or executes input.
function shellTokens(source) {
    const keywords = new Set('if then else elif fi for while until do done case esac in function select time coproc'.split(' '));
    const commands = new Set('iptables ip6tables iptables-save ip6tables-save iptables-restore ip6tables-restore ipset nft ip sysctl modprobe set echo printf read exit return export local source test'.split(' '));
    const pattern = /\s+|\\[\s\S]?|'[^']*'?|"(?:\\[\s\S]|[^"\\])*"?|\$\{[^}\n]*\}|\$(?:[a-zA-Z_][\w]*|[0-9@*#?$!\-])|[;|&()<>]+|[^\s\\'"$;|&()<>]+|./gy;
    const tokens = [];
    let i = 0, wordStart = true;
    while (i < source.length) {
        let text, kind = '';
        if (wordStart && source[i] === '#') {
            const end = source.indexOf('\n', i);
            text = source.slice(i, end < 0 ? source.length : end);
            kind = 'comment';
        } else {
            pattern.lastIndex = i;
            text = pattern.exec(source)[0];
            if (/^['"]/.test(text)) kind = 'string';
            else if (text.startsWith('$') && text.length > 1) kind = 'variable';
            else if (/^[;|&()<>]/.test(text)) kind = 'operator';
            else if (wordStart && keywords.has(text)) kind = 'keyword';
            else if (wordStart && commands.has(text)) kind = 'command';
            else if (wordStart && /^--?[a-zA-Z]/.test(text)) kind = 'option';
        }
        tokens.push({ text, kind });
        i += text.length;
        if (text === '\\\n') continue;
        wordStart = /^\s/.test(text) || kind === 'operator';
    }
    return tokens;
}

function attachHighlight(editor, layer) {
    let previous;
    function scroll() {
        layer.scrollTop = editor.scrollTop;
        layer.scrollLeft = editor.scrollLeft;
    }
    function resize() {
        layer.style.width = `${editor.clientWidth}px`;
        layer.style.height = `${editor.clientHeight}px`;
        scroll();
    }
    function update() {
        if (editor.value !== previous) {
            previous = editor.value;
            const fragment = document.createDocumentFragment();
            for (const { text, kind } of shellTokens(previous)) {
                if (!kind) fragment.append(document.createTextNode(text));
                else {
                    const span = document.createElement('span');
                    span.className = `syntax-${kind}`;
                    span.textContent = text;
                    fragment.append(span);
                }
            }
            // Preserve the last empty line and the native textarea's scroll range.
            if (previous.endsWith('\n')) fragment.append(document.createTextNode(' '));
            layer.replaceChildren(fragment);
        }
        resize();
    }
    editor.addEventListener('scroll', scroll);
    new ResizeObserver(resize).observe(editor);
    return update;
}

if (typeof module !== 'undefined') module.exports = { shellTokens };
