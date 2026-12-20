/* rekordbox 7's default keyboard shortcuts (and The Crate's own, OWN), from its "Default Keyboard Shortcut Reference" (rekordbox 7.0.5,
 * cdn.rekordbox.com), Performance 1 and Performance 2, and which of them The Crate's Cue Editor does.
 * Each row: [group, what it does, its key (one for both decks, or [deck 1, deck 2]), what the Cue Editor does with
 * it (none: not in The Crate; a list: one for each key of "a|b")]. A key is written as "Cmd+Shift+Left"; "a|b" is
 * either key. On Windows ⌘ is Ctrl. Which set the Cue Editor uses is picked on the Shortcuts page (kept in the
 * browser). Read by the Cue Editor (cueeditor.js: its keys) and the Shortcuts page (/keys).
 */
(() => {
  const mac = typeof navigator === 'undefined' || /Mac|iP/.test(navigator.platform || navigator.userAgent || '');
  const FIND = mac ? 'Ctrl+F' : 'Opt+F';  // (rekordbox: ⌃F on a Mac, Alt+F on Windows)
  const range = (fn, keys1, keys2, act) => keys1.map((k, i) => [fn(i), keys2 ? [k, keys2[i]] : k, act ? act(i) : undefined]);
  const ABCD = 'ABCD';
  // The Crate's own, in both sets (no rekordbox key does it): the picked cue to the playhead
  const OWN = [['Cue Editor', 'Move here: the picked cue to the playhead', 'Ctrl+M', 'here']];
  const P1 = [
    ['Browse', 'Load to deck', ['Shift+Left', 'Shift+Right'], 'load'],
    ['Browse', 'Instant doubles', ['Cmd+Shift+Left', 'Cmd+Shift+Right'], 'double'],
    ['Browse', 'Undo track load', 'Cmd+Z', 'unload'],
    ['Browse', 'Locate the track on the deck', 'Cmd+L', 'locate'],
    ['Browse', 'Switch to Tag List', 'Cmd+Shift+L'],
    ['Browse', 'Information window', 'Cmd+I'],
    ['Browse', 'Show split screen', '`'],
    ['Browse', 'Display in bold', 'Cmd+B', 'bold'],
    ['Deck', 'Play / pause', ['Z', 'N'], 'play'],
    ['Deck', 'Cue', ['A', 'H'], 'cue'],
    ['Deck', 'Back to the start of the track', ['Shift+A', 'Shift+H'], 'start'],
    ['Deck', 'Jump forward', ['Cmd+T', 'Cmd+P'], 'jump:1'],
    ['Deck', 'Jump back', ['Cmd+R', 'Cmd+O'], 'jump:-1'],
    ['Deck', 'Next track', ['Opt+A', 'Opt+H'], 'track:1'],
    ['Deck', 'Previous track', ['Opt+Q', 'Opt+Y'], 'track:-1'],
    ['Deck', 'Slip reverse', ['S', 'J'], 'slip'],
    ['Tempo and sync', 'Beat sync', ['Q', 'Y'], 'sync'],
    ['Tempo and sync', 'Beat sync master', ['Shift+Q', 'Shift+Y'], 'master'],
    ['Tempo and sync', 'Pitch bend +', ['E', 'I'], 'bend:1'],
    ['Tempo and sync', 'Pitch bend −', ['W', 'U'], 'bend:-1'],
    ['Tempo and sync', 'Tempo up', ['Shift+E', 'Shift+I'], 'tempo:1'],
    ['Tempo and sync', 'Tempo down', ['Shift+W', 'Shift+U'], 'tempo:-1'],
    ['Tempo and sync', 'Master tempo', ['Shift+5', 'Shift+O'], 'keylock'],
    ...range(i => 'Hot cue ' + ABCD[i], ['1', '2', '3', '4'], ['6', '7', '8', '9'], i => 'hot:' + i).map(r => ['Hot cues', ...r]),
    ...range(i => 'Clear hot cue ' + ABCD[i], ['Cmd+Shift+1', 'Cmd+Shift+2', 'Cmd+Shift+3', 'Cmd+Shift+4'], ['Cmd+Shift+6', 'Cmd+Shift+7', 'Cmd+Shift+8', 'Cmd+Shift+9'], i => 'clear:' + i).map(r => ['Hot cues', ...r]),
    ['Memory cues', 'Set memory cue', ['Shift+T', 'Shift+P'], 'mset'],
    ['Memory cues', 'Delete memory cue', ['Shift+R', 'Shift+O'], 'mdel'],
    ['Memory cues', 'Next memory cue', ['T', 'P'], 'mcall:1'],
    ['Memory cues', 'Previous memory cue', ['R', 'O'], 'mcall:-1'],
    ['Loops', 'Loop in', ['D', 'K'], 'in'],
    ['Loops', 'Loop out', ['F', 'L'], 'out'],
    ['Loops', 'Exit / reloop', ['G', ';'], 'reloop'],
    ['Loops', 'Auto beat loop on / off', ['Shift+F', 'Shift+L'], 'auto'],
    ['Loops', 'Halve the loop', ['Shift+D', 'Shift+K'], 'half'],
    ['Loops', 'Double the loop', ['Shift+G', 'Shift+;'], 'twice'],
    ...range(i => ['1/2', '1', '2', '4', '8'][i] + ' beat loop', ['Cmd+1', 'Cmd+2', 'Cmd+3', 'Cmd+4', 'Cmd+5'], ['Cmd+6', 'Cmd+7', 'Cmd+8', 'Cmd+9', 'Cmd+0'],
      i => 'beats:' + [0.5, 1, 2, 4, 8][i]).map(r => ['Loops', ...r]),
    ['Beat grid', 'Show the grid panel', ['Opt+G', 'Opt+;'], 'grid'],
    ['Beat grid', 'Beat grid to the playhead', ['Opt+3', 'Opt+8'], 'gdown'],
    ['Beat grid', 'Fine shift the grid right', ['Opt+4', 'Opt+9'], 'gshift:1'],
    ['Beat grid', 'Fine shift the grid left', ['Opt+2', 'Opt+7'], 'gshift:-1'],
    ['Beat grid', 'Expand the beat intervals', ['Opt+E', 'Opt+I'], 'gwide:-1'],
    ['Beat grid', 'Shrink the beat intervals', ['Opt+W', 'Opt+U'], 'gwide:1'],
    ['Beat grid', 'Metronome volume', ['Opt+1', 'Opt+6'], 'metro'],
    ['Zoom', 'Zoom in', '=|Shift+-', 'zoom:1'],
    ['Zoom', 'Zoom out', '-', 'zoom:-1'],
    ['Zoom', 'Reset the zoom', 'Shift+=', 'zoom:0'],
    ['Sampler', 'Play slots 1–4', 'X|C|V|B'],
    ['Sampler', 'Play slots 9–12', 'M|,|.|/'],
    ['Sampler', 'Pause slots 1–4', 'Shift+X|Shift+C|Shift+V|Shift+B'],
    ['Sampler', 'Pause slots 9–12', 'Shift+M|Shift+,|Shift+.|Shift+/'],
    ['Sequences', 'Play the sequence', ['Cmd+Q', 'Cmd+Y']],
    ['Sequences', 'Previous sequence', ['Cmd+S', 'Cmd+J']],
    ['Sequences', 'Next sequence', ['Cmd+D', 'Cmd+K']],
    ['Recording', 'Start / pause recording', 'Cmd+Return'],
    ['General', 'Search the collection', FIND, 'find'],
    ['View', 'Toggle the layout', 'Space'],
    ['Playlist', 'New playlist', 'Cmd+N'],
    ...OWN,
  ];
  const hot = '12345', hot2 = '67890', each = (pre, keys) => keys.split('').map(k => pre + k).join('|');
  const P2 = [
    ['Browse', 'Load to the left / right deck', ['Shift+Left', 'Shift+Right'], 'load'],
    ['Browse', 'Instant doubles', ['Cmd+Shift+Left', 'Cmd+Shift+Right'], 'double'],
    ['Browse', 'Undo track load', 'Cmd+Z', 'unload'],
    ['Browse', 'Locate the track on the deck', 'Cmd+L', 'locate'],
    ['Browse', 'Information window', 'Cmd+I'],
    ['Browse', 'Show split screen', '`'],
    ['Browse', 'Display in bold', 'Cmd+B', 'bold'],
    ['Deck', 'Play / pause', ['W', 'S'], 'play'],
    ['Deck', 'Cue', ['I', 'K'], 'cue'],
    ['Deck', 'Reverse', ['Q', 'A'], 'rev'],
    ['Deck', 'Slip reverse', ['U', 'J'], 'slip'],
    ['Deck', 'Next track', ['Opt+W', 'Opt+S'], 'track:1'],
    ['Deck', 'Previous track', ['Opt+Q', 'Opt+A'], 'track:-1'],
    ['Deck', 'Time mode ABS / REL / INT / THR', ['F1|F2|F3|F4', 'F6|F7|F8|F9']],
    ['Tempo and sync', 'Master tempo', ['F5', 'F10'], 'keylock'],
    ['Tempo and sync', 'Pitch bend +', ['Y', 'H'], 'bend:1'],
    ['Tempo and sync', 'Pitch bend −', ['T', 'G'], 'bend:-1'],
    ['Tempo and sync', 'Tempo up (small)', ['R', 'F'], 'tempo:0.2'],
    ['Tempo and sync', 'Tempo down (small)', ['E', 'D'], 'tempo:-0.2'],
    ['Hot cues', 'Hot cue A–E', [each('', hot), each('', hot2)], [0, 1, 2, 3, 4].map(i => 'hot:' + i)],
    ['Hot cues', 'Clear hot cue A–E', [each('Cmd+Shift+', hot), each('Cmd+Shift+', hot2)], [0, 1, 2, 3, 4].map(i => 'clear:' + i)],
    ['Loops', 'Loop in', ['O', 'L'], 'in'],
    ['Loops', 'Loop out', ['P', ';'], 'out'],
    ['Loops', 'Exit / reloop', ['Opt+[', "Opt+'"], 'reloop'],  // (rekordbox's ⌥@ ⌥: on a Japanese keyboard: these keys)
    ['Loops', '1/8, 1/4, 1/2, 1, 2 beat loop', [each('Opt+', hot), each('Opt+', hot2)], [0.125, 0.25, 0.5, 1, 2].map(n => 'beats:' + n)],
    ['Beat grid', 'Halve the BPM', 'Opt+Down', 'bpm:-1'],
    ['Beat grid', 'Double the BPM', 'Opt+Up', 'bpm:1'],
    ['Beat grid', 'Show the grid panel', 'Opt+Space', 'grid'],
    ['Zoom', 'Zoom in', 'Shift+-', 'zoom:1'],
    ['Zoom', 'Zoom out', '-', 'zoom:-1'],
    ['Sampler', 'Play slots 1–6', 'Z|X|C|V|B|N'],
    ['Sampler', 'Pause slots 1–6', 'Opt+Z|Opt+X|Opt+C|Opt+V|Opt+B|Opt+N'],
    ['Recording', 'Start / pause recording', 'Cmd+N'],
    ['General', 'Search the collection', FIND, 'find'],
    ['General', 'Quit', 'Esc'],
    ['General', 'Show in Finder', 'Cmd+R', 'reveal'],
    ['View', 'Toggle the layout', 'Space'],
    ...OWN,
  ];
  // The keys the browser or the Mac keeps for itself: a page never gets them (Chrome's reserved keys; the Mac's
  // screenshots)
  const KEPT = { 'Cmd+T': 'browser', 'Cmd+N': 'browser', 'Cmd+W': 'browser', 'Cmd+Q': 'browser', 'Cmd+Shift+3': 'Mac', 'Cmd+Shift+4': 'Mac', 'Cmd+Shift+5': 'Mac' };
  // rekordbox's own list gives one key to two rows: this one does it (⇧O: Delete memory cue on deck 2, not Master tempo)
  const OWNER = { P1: { 'Shift+O': 'mdel' } };
  const NAMED = { Left: 'ArrowLeft', Right: 'ArrowRight', Up: 'ArrowUp', Down: 'ArrowDown', Space: 'Space', Return: 'Enter', Esc: 'Escape',
    '=': 'Equal', '-': 'Minus', '`': 'Backquote', ';': 'Semicolon', ',': 'Comma', '.': 'Period', '/': 'Slash', '[': 'BracketLeft', "'": 'Quote' };
  const SHOW = { Left: '←', Right: '→', Up: '↑', Down: '↓', Return: '↩' };
  // "Cmd+Shift+Left" → the physical key (KeyboardEvent.code, so a Mac's ⌥ letters still match) and its modifiers
  function parse(spec) {
    const p = spec.split('+'), k = p.pop() || '+', m = new Set(p);
    const code = NAMED[k] || (/^[A-Z]$/.test(k) ? 'Key' + k : /^[0-9]$/.test(k) ? 'Digit' + k : /^F\d+$/.test(k) ? k : null);
    return { code, shift: m.has('Shift'), cmd: m.has('Cmd'), alt: m.has('Opt'), ctrl: m.has('Ctrl') };
  }
  // one id for a key as written and for a key pressed (on Windows rekordbox's ⌘ is Ctrl)
  const id = k => [k.code, +!!k.shift, +!!(mac ? k.cmd : 0), +!!k.alt, +!!(mac ? k.ctrl : k.cmd || k.ctrl)].join('|');
  const pressed = e => id({ code: e.code, shift: e.shiftKey, cmd: e.metaKey, alt: e.altKey, ctrl: e.ctrlKey });
  function label(spec) {
    return spec.split('|').map(one => { const p = one.split('+'), k = p.pop() || '+', m = new Set(p);
      const mods = mac ? (m.has('Ctrl') ? '⌃' : '') + (m.has('Opt') ? '⌥' : '') + (m.has('Shift') ? '⇧' : '') + (m.has('Cmd') ? '⌘' : '')
        : (m.has('Cmd') || m.has('Ctrl') ? 'Ctrl+' : '') + (m.has('Opt') ? 'Alt+' : '') + (m.has('Shift') ? 'Shift+' : '');
      return mods + (SHOW[k] || k); }).join(' ');
  }
  const kept = spec => KEPT[spec] || null;
  const rows = list => list.map(([g, f, k, a]) => ({ g, f, k, a: a || null }));
  const SETS = { P1: rows(P1), P2: rows(P2) };
  // what one key of a row does (none: nothing here, as the browser keeps it or another row has it)
  function act(set, r, spec) {
    if (!r.a || KEPT[spec]) return null;
    const own = (OWNER[set] || {})[spec], keys = [].concat(r.k), alts = keys.map(k => k.split('|')).find(a => a.includes(spec)) || [];
    const a = Array.isArray(r.a) ? r.a[alts.indexOf(spec)] : r.a;
    return own && own !== a ? null : a || null;
  }
  // every key of a set → [what it does, the deck (−1: the one you last touched)]
  function binds(set) {
    const out = new Map();
    (SETS[set] || []).forEach(r => [].concat(r.k).forEach((k, d) => k.split('|').forEach(one => {
      const a = act(set, r, one); if (a) out.set(id(parse(one)), [a, Array.isArray(r.k) ? d : -1]); })));
    return out;
  }
  // the set the Cue Editor uses: picked on the Shortcuts page, kept in this browser
  const PICK = 'crate.keys';
  const using = () => { try { return localStorage.getItem(PICK) === 'P2' ? 'P2' : 'P1'; } catch (e) { return 'P1'; } };
  const use = set => { try { localStorage.setItem(PICK, set); } catch (e) { /* private window */ } };
  window.crateKeys = { ...SETS, parse, id, pressed, label, kept, mac, act, binds, using, use, PICK };
})();
