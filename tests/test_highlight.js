'use strict';
const assert = require('node:assert/strict');
const { shellTokens } = require('../ui/highlight.js');
const source = '#!/bin/bash\nif test "$WAN"; then\n  iptables -A INPUT --comment "# not a comment"\n  ip6tables -A INPUT # comment\n  echo ${HOME} abc#def \\#literal\nfi\n';
const tokens = shellTokens(source);
assert.equal(tokens.map(t => t.text).join(''), source);
for (const [text, kind] of [['#!/bin/bash', 'comment'], ['if', 'keyword'], ['iptables', 'command'], ['ip6tables', 'command'], ['-A', 'option'], ['--comment', 'option'], ['"# not a comment"', 'string'], ['# comment', 'comment'], ['${HOME}', 'variable'], ['abc#def', ''], ['\\#', '']]) {
    assert.ok(tokens.some(t => t.text === text && t.kind === kind), `${text}: ${kind}`);
}
for (const text of ['', 'echo "unfinished', "echo 'unfinished", 'echo \\', '$', '<img src=x onerror=alert(1)>', 'x=2001:db8::1\n', 'echo foo\\\n#bar', '\n\t  ', 'echo "a\\"b"', 'a'.repeat(262144)]) {
    assert.equal(shellTokens(text).map(t => t.text).join(''), text);
}
assert.ok(!shellTokens('echo a\\ #literal').some(t => t.kind === 'comment'));
console.log('Shell highlighting tests passed');
