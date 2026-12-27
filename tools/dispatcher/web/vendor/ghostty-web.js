// ghostty-web 0.4.0-next.20.g1858a59 · MIT · see ghostty-LICENSE and tools/vendor_ghostty.py
var H = /* @__PURE__ */ ((B) => (B[B.CURSOR_KEY_APPLICATION = 0] = "CURSOR_KEY_APPLICATION", B[B.KEYPAD_KEY_APPLICATION = 1] = "KEYPAD_KEY_APPLICATION", B[B.IGNORE_KEYPAD_WITH_NUMLOCK = 2] = "IGNORE_KEYPAD_WITH_NUMLOCK", B[B.ALT_ESC_PREFIX = 3] = "ALT_ESC_PREFIX", B[B.MODIFY_OTHER_KEYS_STATE_2 = 4] = "MODIFY_OTHER_KEYS_STATE_2", B[B.KITTY_KEYBOARD_FLAGS = 5] = "KITTY_KEYBOARD_FLAGS", B))(H || {}), u = /* @__PURE__ */ ((B) => (B[B.RELEASE = 0] = "RELEASE", B[B.PRESS = 1] = "PRESS", B[B.REPEAT = 2] = "REPEAT", B))(u || {}), i = /* @__PURE__ */ ((B) => (B[B.UNIDENTIFIED = 0] = "UNIDENTIFIED", B[B.GRAVE = 1] = "GRAVE", B[B.BACKSLASH = 2] = "BACKSLASH", B[B.BRACKET_LEFT = 3] = "BRACKET_LEFT", B[B.BRACKET_RIGHT = 4] = "BRACKET_RIGHT", B[B.COMMA = 5] = "COMMA", B[B.ZERO = 6] = "ZERO", B[B.ONE = 7] = "ONE", B[B.TWO = 8] = "TWO", B[B.THREE = 9] = "THREE", B[B.FOUR = 10] = "FOUR", B[B.FIVE = 11] = "FIVE", B[B.SIX = 12] = "SIX", B[B.SEVEN = 13] = "SEVEN", B[B.EIGHT = 14] = "EIGHT", B[B.NINE = 15] = "NINE", B[B.EQUAL = 16] = "EQUAL", B[B.INTL_BACKSLASH = 17] = "INTL_BACKSLASH", B[B.INTL_RO = 18] = "INTL_RO", B[B.INTL_YEN = 19] = "INTL_YEN", B[B.A = 20] = "A", B[B.B = 21] = "B", B[B.C = 22] = "C", B[B.D = 23] = "D", B[B.E = 24] = "E", B[B.F = 25] = "F", B[B.G = 26] = "G", B[B.H = 27] = "H", B[B.I = 28] = "I", B[B.J = 29] = "J", B[B.K = 30] = "K", B[B.L = 31] = "L", B[B.M = 32] = "M", B[B.N = 33] = "N", B[B.O = 34] = "O", B[B.P = 35] = "P", B[B.Q = 36] = "Q", B[B.R = 37] = "R", B[B.S = 38] = "S", B[B.T = 39] = "T", B[B.U = 40] = "U", B[B.V = 41] = "V", B[B.W = 42] = "W", B[B.X = 43] = "X", B[B.Y = 44] = "Y", B[B.Z = 45] = "Z", B[B.MINUS = 46] = "MINUS", B[B.PERIOD = 47] = "PERIOD", B[B.QUOTE = 48] = "QUOTE", B[B.SEMICOLON = 49] = "SEMICOLON", B[B.SLASH = 50] = "SLASH", B[B.ALT_LEFT = 51] = "ALT_LEFT", B[B.ALT_RIGHT = 52] = "ALT_RIGHT", B[B.BACKSPACE = 53] = "BACKSPACE", B[B.CAPS_LOCK = 54] = "CAPS_LOCK", B[B.CONTEXT_MENU = 55] = "CONTEXT_MENU", B[B.CONTROL_LEFT = 56] = "CONTROL_LEFT", B[B.CONTROL_RIGHT = 57] = "CONTROL_RIGHT", B[B.ENTER = 58] = "ENTER", B[B.META_LEFT = 59] = "META_LEFT", B[B.META_RIGHT = 60] = "META_RIGHT", B[B.SHIFT_LEFT = 61] = "SHIFT_LEFT", B[B.SHIFT_RIGHT = 62] = "SHIFT_RIGHT", B[B.SPACE = 63] = "SPACE", B[B.TAB = 64] = "TAB", B[B.CONVERT = 65] = "CONVERT", B[B.KANA_MODE = 66] = "KANA_MODE", B[B.NON_CONVERT = 67] = "NON_CONVERT", B[B.DELETE = 68] = "DELETE", B[B.END = 69] = "END", B[B.HELP = 70] = "HELP", B[B.HOME = 71] = "HOME", B[B.INSERT = 72] = "INSERT", B[B.PAGE_DOWN = 73] = "PAGE_DOWN", B[B.PAGE_UP = 74] = "PAGE_UP", B[B.DOWN = 75] = "DOWN", B[B.LEFT = 76] = "LEFT", B[B.RIGHT = 77] = "RIGHT", B[B.UP = 78] = "UP", B[B.NUM_LOCK = 79] = "NUM_LOCK", B[B.KP_0 = 80] = "KP_0", B[B.KP_1 = 81] = "KP_1", B[B.KP_2 = 82] = "KP_2", B[B.KP_3 = 83] = "KP_3", B[B.KP_4 = 84] = "KP_4", B[B.KP_5 = 85] = "KP_5", B[B.KP_6 = 86] = "KP_6", B[B.KP_7 = 87] = "KP_7", B[B.KP_8 = 88] = "KP_8", B[B.KP_9 = 89] = "KP_9", B[B.KP_PLUS = 90] = "KP_PLUS", B[B.KP_BACKSPACE = 91] = "KP_BACKSPACE", B[B.KP_CLEAR = 92] = "KP_CLEAR", B[B.KP_CLEAR_ENTRY = 93] = "KP_CLEAR_ENTRY", B[B.KP_COMMA = 94] = "KP_COMMA", B[B.KP_PERIOD = 95] = "KP_PERIOD", B[B.KP_DIVIDE = 96] = "KP_DIVIDE", B[B.KP_ENTER = 97] = "KP_ENTER", B[B.KP_EQUAL = 98] = "KP_EQUAL", B[B.KP_MEMORY_ADD = 99] = "KP_MEMORY_ADD", B[B.KP_MEMORY_CLEAR = 100] = "KP_MEMORY_CLEAR", B[B.KP_MEMORY_RECALL = 101] = "KP_MEMORY_RECALL", B[B.KP_MEMORY_STORE = 102] = "KP_MEMORY_STORE", B[B.KP_MEMORY_SUBTRACT = 103] = "KP_MEMORY_SUBTRACT", B[B.KP_MULTIPLY = 104] = "KP_MULTIPLY", B[B.KP_PAREN_LEFT = 105] = "KP_PAREN_LEFT", B[B.KP_PAREN_RIGHT = 106] = "KP_PAREN_RIGHT", B[B.KP_MINUS = 107] = "KP_MINUS", B[B.KP_SEPARATOR = 108] = "KP_SEPARATOR", B[B.NUMPAD_UP = 109] = "NUMPAD_UP", B[B.NUMPAD_DOWN = 110] = "NUMPAD_DOWN", B[B.NUMPAD_RIGHT = 111] = "NUMPAD_RIGHT", B[B.NUMPAD_LEFT = 112] = "NUMPAD_LEFT", B[B.NUMPAD_BEGIN = 113] = "NUMPAD_BEGIN", B[B.NUMPAD_HOME = 114] = "NUMPAD_HOME", B[B.NUMPAD_END = 115] = "NUMPAD_END", B[B.NUMPAD_INSERT = 116] = "NUMPAD_INSERT", B[B.NUMPAD_DELETE = 117] = "NUMPAD_DELETE", B[B.NUMPAD_PAGE_UP = 118] = "NUMPAD_PAGE_UP", B[B.NUMPAD_PAGE_DOWN = 119] = "NUMPAD_PAGE_DOWN", B[B.ESCAPE = 120] = "ESCAPE", B[B.F1 = 121] = "F1", B[B.F2 = 122] = "F2", B[B.F3 = 123] = "F3", B[B.F4 = 124] = "F4", B[B.F5 = 125] = "F5", B[B.F6 = 126] = "F6", B[B.F7 = 127] = "F7", B[B.F8 = 128] = "F8", B[B.F9 = 129] = "F9", B[B.F10 = 130] = "F10", B[B.F11 = 131] = "F11", B[B.F12 = 132] = "F12", B[B.F13 = 133] = "F13", B[B.F14 = 134] = "F14", B[B.F15 = 135] = "F15", B[B.F16 = 136] = "F16", B[B.F17 = 137] = "F17", B[B.F18 = 138] = "F18", B[B.F19 = 139] = "F19", B[B.F20 = 140] = "F20", B[B.F21 = 141] = "F21", B[B.F22 = 142] = "F22", B[B.F23 = 143] = "F23", B[B.F24 = 144] = "F24", B[B.F25 = 145] = "F25", B[B.FN_LOCK = 146] = "FN_LOCK", B[B.PRINT_SCREEN = 147] = "PRINT_SCREEN", B[B.SCROLL_LOCK = 148] = "SCROLL_LOCK", B[B.PAUSE = 149] = "PAUSE", B[B.BROWSER_BACK = 150] = "BROWSER_BACK", B[B.BROWSER_FAVORITES = 151] = "BROWSER_FAVORITES", B[B.BROWSER_FORWARD = 152] = "BROWSER_FORWARD", B[B.BROWSER_HOME = 153] = "BROWSER_HOME", B[B.BROWSER_REFRESH = 154] = "BROWSER_REFRESH", B[B.BROWSER_SEARCH = 155] = "BROWSER_SEARCH", B[B.BROWSER_STOP = 156] = "BROWSER_STOP", B[B.EJECT = 157] = "EJECT", B[B.LAUNCH_APP_1 = 158] = "LAUNCH_APP_1", B[B.LAUNCH_APP_2 = 159] = "LAUNCH_APP_2", B[B.LAUNCH_MAIL = 160] = "LAUNCH_MAIL", B[B.MEDIA_PLAY_PAUSE = 161] = "MEDIA_PLAY_PAUSE", B[B.MEDIA_SELECT = 162] = "MEDIA_SELECT", B[B.MEDIA_STOP = 163] = "MEDIA_STOP", B[B.MEDIA_TRACK_NEXT = 164] = "MEDIA_TRACK_NEXT", B[B.MEDIA_TRACK_PREVIOUS = 165] = "MEDIA_TRACK_PREVIOUS", B[B.POWER = 166] = "POWER", B[B.SLEEP = 167] = "SLEEP", B[B.AUDIO_VOLUME_DOWN = 168] = "AUDIO_VOLUME_DOWN", B[B.AUDIO_VOLUME_MUTE = 169] = "AUDIO_VOLUME_MUTE", B[B.AUDIO_VOLUME_UP = 170] = "AUDIO_VOLUME_UP", B[B.WAKE_UP = 171] = "WAKE_UP", B[B.COPY = 172] = "COPY", B[B.CUT = 173] = "CUT", B[B.PASTE = 174] = "PASTE", B))(i || {}), r = /* @__PURE__ */ ((B) => (B[B.NONE = 0] = "NONE", B[B.SHIFT = 1] = "SHIFT", B[B.CTRL = 2] = "CTRL", B[B.ALT = 4] = "ALT", B[B.SUPER = 8] = "SUPER", B[B.CAPSLOCK = 16] = "CAPSLOCK", B[B.NUMLOCK = 32] = "NUMLOCK", B))(r || {}), O = /* @__PURE__ */ ((B) => (B[B.NONE = 0] = "NONE", B[B.PARTIAL = 1] = "PARTIAL", B[B.FULL = 2] = "FULL", B))(O || {});
const f = 80;
var G = /* @__PURE__ */ ((B) => (B[B.BOLD = 1] = "BOLD", B[B.ITALIC = 2] = "ITALIC", B[B.UNDERLINE = 4] = "UNDERLINE", B[B.STRIKETHROUGH = 8] = "STRIKETHROUGH", B[B.INVERSE = 16] = "INVERSE", B[B.INVISIBLE = 32] = "INVISIBLE", B[B.BLINK = 64] = "BLINK", B[B.FAINT = 128] = "FAINT", B))(G || {});
class q {
  constructor(A) {
    this.exports = A.exports, this.memory = this.exports.memory;
  }
  createKeyEncoder() {
    return new W(this.exports);
  }
  createTerminal(A = 80, Q = 24, g) {
    return new P(this.exports, this.memory, A, Q, g);
  }
  static async load(A) {
    if (A)
      return q.loadFromPath(A);
    const Q = new URL("/ghostty-vt.wasm", self.location), g = [];
    if (Q.protocol === "file:") {
      let C = Q.pathname;
      C.match(/^\/[A-Za-z]:\//) && (C = C.slice(1)), g.push(C);
    }
    g.push(Q.href, "./ghostty-vt.wasm", "/ghostty-vt.wasm");
    let E = null;
    for (const C of g)
      try {
        return await q.loadFromPath(C);
      } catch (I) {
        E = I instanceof Error ? I : new Error(String(I));
      }
    throw E || new Error("Failed to load Ghostty WASM");
  }
  static async loadFromPath(A) {
    let Q;
    if (!Q) {
      const C = await fetch(A);
      if (!C.ok)
        throw new Error(`Failed to fetch WASM: ${C.status} ${C.statusText}`);
      if (Q = await C.arrayBuffer(), Q.byteLength === 0)
        throw new Error(`WASM file is empty (0 bytes). Check path: ${A}`);
    }
    if (!Q)
      throw new Error(`Could not load WASM from path: ${A}`);
    const g = await WebAssembly.compile(Q), E = await WebAssembly.instantiate(g, {
      env: {
        log: () => {}
      }
    });
    return new q(E);
  }
}
class W {
  constructor(A) {
    this.encoder = 0, this.exports = A;
    const Q = this.exports.ghostty_wasm_alloc_opaque(), g = this.exports.ghostty_key_encoder_new(0, Q);
    if (g !== 0)
      throw new Error(`Failed to create key encoder: ${g}`);
    const E = new DataView(this.exports.memory.buffer);
    this.encoder = E.getUint32(Q, !0), this.exports.ghostty_wasm_free_opaque(Q);
  }
  setOption(A, Q) {
    const g = this.exports.ghostty_wasm_alloc_u8();
    new DataView(this.exports.memory.buffer).setUint8(g, typeof Q == "boolean" ? Q ? 1 : 0 : Q), this.exports.ghostty_key_encoder_setopt(this.encoder, A, g), this.exports.ghostty_wasm_free_u8(g);
  }
  setKittyFlags(A) {
    this.setOption(H.KITTY_KEYBOARD_FLAGS, A);
  }
  encode(A) {
    const Q = this.exports.ghostty_wasm_alloc_opaque(), g = this.exports.ghostty_key_event_new(0, Q);
    if (g !== 0)
      throw new Error(`Failed to create key event: ${g}`);
    const E = new DataView(this.exports.memory.buffer), C = E.getUint32(Q, !0);
    if (this.exports.ghostty_wasm_free_opaque(Q), this.exports.ghostty_key_event_set_action(C, A.action), this.exports.ghostty_key_event_set_key(C, A.key), this.exports.ghostty_key_event_set_mods(C, A.mods), A.utf8) {
      const k = new TextEncoder().encode(A.utf8), t = this.exports.ghostty_wasm_alloc_u8_array(k.length);
      new Uint8Array(this.exports.memory.buffer).set(k, t), this.exports.ghostty_key_event_set_utf8(C, t, k.length), this.exports.ghostty_wasm_free_u8_array(t, k.length);
    }
    const I = 32, D = this.exports.ghostty_wasm_alloc_u8_array(I), o = this.exports.ghostty_wasm_alloc_usize(), w = this.exports.ghostty_key_encoder_encode(
      this.encoder,
      C,
      D,
      I,
      o
    );
    if (w !== 0)
      throw this.exports.ghostty_wasm_free_u8_array(D, I), this.exports.ghostty_wasm_free_usize(o), this.exports.ghostty_key_event_free(C), new Error(`Failed to encode key: ${w}`);
    const s = E.getUint32(o, !0), h = new Uint8Array(this.exports.memory.buffer, D, s).slice();
    return this.exports.ghostty_wasm_free_u8_array(D, I), this.exports.ghostty_wasm_free_usize(o), this.exports.ghostty_key_event_free(C), h;
  }
  dispose() {
    this.encoder && (this.exports.ghostty_key_encoder_free(this.encoder), this.encoder = 0);
  }
}
const V = class K {
  constructor(A, Q, g = 80, E = 24, C) {
    var I;
    if (this.viewportBufferPtr = 0, this.viewportBufferSize = 0, this.cellPool = [], this.graphemeBuffer = null, this.graphemeBufferPtr = 0, this.exports = A, this.memory = Q, this._cols = g, this._rows = E, C) {
      const D = this.exports.ghostty_wasm_alloc_u8_array(f);
      if (D === 0)
        throw new Error("Failed to allocate config (out of memory)");
      try {
        const o = new DataView(this.memory.buffer);
        let w = D;
        o.setUint32(w, C.scrollbackLimit ?? 1e4, !0), w += 4, o.setUint32(w, C.fgColor ?? 0, !0), w += 4, o.setUint32(w, C.bgColor ?? 0, !0), w += 4, o.setUint32(w, C.cursorColor ?? 0, !0), w += 4;
        for (let s = 0; s < 16; s++)
          o.setUint32(w, ((I = C.palette) == null ? void 0 : I[s]) ?? 0, !0), w += 4;
        this.handle = this.exports.ghostty_terminal_new_with_config(g, E, D);
      } finally {
        this.exports.ghostty_wasm_free_u8_array(D, f);
      }
    } else
      this.handle = this.exports.ghostty_terminal_new(g, E);
    if (!this.handle)
      throw new Error("Failed to create terminal");
    this.initCellPool();
  }
  get cols() {
    return this._cols;
  }
  get rows() {
    return this._rows;
  }
  // ==========================================================================
  // Lifecycle
  // ==========================================================================
  write(A) {
    const Q = typeof A == "string" ? new TextEncoder().encode(A) : A, g = this.exports.ghostty_wasm_alloc_u8_array(Q.length);
    new Uint8Array(this.memory.buffer).set(Q, g), this.exports.ghostty_terminal_write(this.handle, g, Q.length), this.exports.ghostty_wasm_free_u8_array(g, Q.length);
  }
  resize(A, Q) {
    A === this._cols && Q === this._rows || (this._cols = A, this._rows = Q, this.exports.ghostty_terminal_resize(this.handle, A, Q), this.invalidateBuffers(), this.initCellPool());
  }
  free() {
    this.viewportBufferPtr && (this.exports.ghostty_wasm_free_u8_array(this.viewportBufferPtr, this.viewportBufferSize), this.viewportBufferPtr = 0), this.exports.ghostty_terminal_free(this.handle);
  }
  // ==========================================================================
  // RenderState API - The key performance optimization
  // ==========================================================================
  /**
   * Update render state from terminal.
   *
   * This syncs the RenderState with the current Terminal state.
   * The dirty state (full/partial/none) is stored in the WASM RenderState
   * and can be queried via isRowDirty(). When dirty==full, isRowDirty()
   * returns true for ALL rows.
   *
   * The WASM layer automatically detects screen switches (normal <-> alternate)
   * and returns FULL dirty state when switching screens (e.g., vim exit).
   *
   * Safe to call multiple times - dirty state persists until markClean().
   */
  update() {
    return this.exports.ghostty_render_state_update(this.handle);
  }
  /**
   * Get cursor state from render state.
   * Ensures render state is fresh by calling update().
   */
  getCursor() {
    return this.update(), {
      x: this.exports.ghostty_render_state_get_cursor_x(this.handle),
      y: this.exports.ghostty_render_state_get_cursor_y(this.handle),
      viewportX: this.exports.ghostty_render_state_get_cursor_x(this.handle),
      viewportY: this.exports.ghostty_render_state_get_cursor_y(this.handle),
      visible: this.exports.ghostty_render_state_get_cursor_visible(this.handle),
      blinking: !1,
      // TODO: Add blinking support
      style: "block"
      // TODO: Add style support
    };
  }
  /**
   * Get default colors from render state
   */
  getColors() {
    const A = this.exports.ghostty_render_state_get_bg_color(this.handle), Q = this.exports.ghostty_render_state_get_fg_color(this.handle);
    return {
      background: {
        r: A >> 16 & 255,
        g: A >> 8 & 255,
        b: A & 255
      },
      foreground: {
        r: Q >> 16 & 255,
        g: Q >> 8 & 255,
        b: Q & 255
      },
      cursor: null
      // TODO: Add cursor color support
    };
  }
  /**
   * Check if a specific row is dirty
   */
  isRowDirty(A) {
    return this.exports.ghostty_render_state_is_row_dirty(this.handle, A);
  }
  /**
   * Mark render state as clean (call after rendering)
   */
  markClean() {
    this.exports.ghostty_render_state_mark_clean(this.handle);
  }
  /**
   * Get ALL viewport cells in ONE WASM call - the key performance optimization!
   * Returns a reusable cell array (zero allocation after warmup).
   */
  getViewport() {
    const A = this._cols * this._rows, Q = A * K.CELL_SIZE;
    return (!this.viewportBufferPtr || this.viewportBufferSize < Q) && (this.viewportBufferPtr && this.exports.ghostty_wasm_free_u8_array(this.viewportBufferPtr, this.viewportBufferSize), this.viewportBufferPtr = this.exports.ghostty_wasm_alloc_u8_array(Q), this.viewportBufferSize = Q), this.exports.ghostty_render_state_get_viewport(
      this.handle,
      this.viewportBufferPtr,
      A
    ) < 0 ? this.cellPool : (this.parseCellsIntoPool(this.viewportBufferPtr, A), this.cellPool);
  }
  // ==========================================================================
  // Compatibility methods (delegate to render state)
  // ==========================================================================
  /**
   * Get line - for compatibility, extracts from viewport.
   * Ensures render state is fresh by calling update().
   * Returns a COPY of the cells to avoid pool reference issues.
   */
  getLine(A) {
    if (A < 0 || A >= this._rows)
      return null;
    this.update();
    const Q = this.getViewport(), g = A * this._cols;
    return Q.slice(g, g + this._cols).map((E) => ({ ...E }));
  }
  /** For compatibility with old API */
  isDirty() {
    return this.update() !== O.NONE;
  }
  /**
   * Check if a full redraw is needed (screen change, resize, etc.)
   * Note: This calls update() to ensure fresh state. Safe to call multiple times.
   */
  needsFullRedraw() {
    return this.update() === O.FULL;
  }
  /** Mark render state as clean after rendering */
  clearDirty() {
    this.markClean();
  }
  // ==========================================================================
  // Terminal modes
  // ==========================================================================
  isAlternateScreen() {
    return !!this.exports.ghostty_terminal_is_alternate_screen(this.handle);
  }
  hasBracketedPaste() {
    return this.getMode(2004, !1);
  }
  hasFocusEvents() {
    return this.getMode(1004, !1);
  }
  hasMouseTracking() {
    return this.exports.ghostty_terminal_has_mouse_tracking(this.handle) !== 0;
  }
  // ==========================================================================
  // Extended API (scrollback, modes, etc.)
  // ==========================================================================
  /** Get dimensions - for compatibility */
  getDimensions() {
    return { cols: this._cols, rows: this._rows };
  }
  /** Get number of scrollback lines (history, not including active screen) */
  getScrollbackLength() {
    return this.exports.ghostty_terminal_get_scrollback_length(this.handle);
  }
  /**
   * Get a line from the scrollback buffer.
   * Ensures render state is fresh by calling update().
   * @param offset 0 = oldest line, (length-1) = most recent scrollback line
   */
  getScrollbackLine(A) {
    const Q = this._cols * K.CELL_SIZE;
    (!this.viewportBufferPtr || this.viewportBufferSize < Q) && (this.viewportBufferPtr && this.exports.ghostty_wasm_free_u8_array(this.viewportBufferPtr, this.viewportBufferSize), this.viewportBufferPtr = this.exports.ghostty_wasm_alloc_u8_array(Q), this.viewportBufferSize = Q), this.update();
    const g = this.exports.ghostty_terminal_get_scrollback_line(
      this.handle,
      A,
      this.viewportBufferPtr,
      this._cols
    );
    if (g < 0)
      return null;
    const E = [], C = this.memory.buffer, I = new Uint8Array(C, this.viewportBufferPtr, g * K.CELL_SIZE), D = new DataView(C, this.viewportBufferPtr, g * K.CELL_SIZE);
    for (let o = 0; o < g; o++) {
      const w = o * K.CELL_SIZE;
      E.push({
        codepoint: D.getUint32(w, !0),
        fg_r: I[w + 4],
        fg_g: I[w + 5],
        fg_b: I[w + 6],
        bg_r: I[w + 7],
        bg_g: I[w + 8],
        bg_b: I[w + 9],
        flags: I[w + 10],
        width: I[w + 11],
        hyperlink_id: D.getUint16(w + 12, !0),
        grapheme_len: I[w + 14]
      });
    }
    return E;
  }
  /** Check if a row in the active screen is wrapped (soft-wrapped to next line) */
  isRowWrapped(A) {
    return this.exports.ghostty_terminal_is_row_wrapped(this.handle, A) !== 0;
  }
  /**
   * Get the hyperlink URI for a cell at the given position.
   * @param row Row index (0-based, in active viewport)
   * @param col Column index (0-based)
   * @returns The URI string, or null if no hyperlink at that position
   */
  getHyperlinkUri(A, Q) {
    if (!this.exports.ghostty_terminal_get_hyperlink_uri)
      return null;
    const g = [2048, 8192, 32768];
    for (const E of g) {
      const C = this.exports.ghostty_wasm_alloc_u8_array(E);
      try {
        const I = this.exports.ghostty_terminal_get_hyperlink_uri(
          this.handle,
          A,
          Q,
          C,
          E
        );
        if (I === 0)
          return null;
        if (I === -1)
          continue;
        if (I < 0)
          return null;
        const D = new Uint8Array(this.memory.buffer, C, I);
        return new TextDecoder().decode(D.slice());
      } finally {
        this.exports.ghostty_wasm_free_u8_array(C, E);
      }
    }
    return null;
  }
  /**
   * Get the hyperlink URI for a cell in the scrollback buffer.
   * @param offset Scrollback line offset (0 = oldest, scrollback_len-1 = newest)
   * @param col Column index (0-based)
   * @returns The URI string, or null if no hyperlink at that position
   */
  getScrollbackHyperlinkUri(A, Q) {
    if (!this.exports.ghostty_terminal_get_scrollback_hyperlink_uri)
      return null;
    const g = [2048, 8192, 32768];
    for (const E of g) {
      const C = this.exports.ghostty_wasm_alloc_u8_array(E);
      try {
        const I = this.exports.ghostty_terminal_get_scrollback_hyperlink_uri(
          this.handle,
          A,
          Q,
          C,
          E
        );
        if (I === 0)
          return null;
        if (I === -1)
          continue;
        if (I < 0)
          return null;
        const D = new Uint8Array(this.memory.buffer, C, I);
        return new TextDecoder().decode(D.slice());
      } finally {
        this.exports.ghostty_wasm_free_u8_array(C, E);
      }
    }
    return null;
  }
  /**
   * Check if there are pending responses from the terminal.
   * Responses are generated by escape sequences like DSR (Device Status Report).
   */
  hasResponse() {
    return this.exports.ghostty_terminal_has_response(this.handle);
  }
  /**
   * Read pending responses from the terminal.
   * Returns the response string, or null if no responses pending.
   *
   * Responses are generated by escape sequences that require replies:
   * - DSR 6 (cursor position): Returns \x1b[row;colR
   * - DSR 5 (operating status): Returns \x1b[0n
   */
  readResponse() {
    if (!this.hasResponse())
      return null;
    const A = 256, Q = this.exports.ghostty_wasm_alloc_u8_array(A);
    try {
      const g = this.exports.ghostty_terminal_read_response(this.handle, Q, A);
      if (g <= 0)
        return null;
      const E = new Uint8Array(this.memory.buffer, Q, g);
      return new TextDecoder().decode(E.slice());
    } finally {
      this.exports.ghostty_wasm_free_u8_array(Q, A);
    }
  }
  /**
   * Query arbitrary terminal mode by number
   * @param mode Mode number (e.g., 25 for cursor visibility, 2004 for bracketed paste)
   * @param isAnsi True for ANSI modes, false for DEC modes (default: false)
   */
  getMode(A, Q = !1) {
    return this.exports.ghostty_terminal_get_mode(this.handle, A, Q) !== 0;
  }
  // ==========================================================================
  // Private helpers
  // ==========================================================================
  initCellPool() {
    const A = this._cols * this._rows;
    if (this.cellPool.length < A)
      for (let Q = this.cellPool.length; Q < A; Q++)
        this.cellPool.push({
          codepoint: 0,
          fg_r: 204,
          fg_g: 204,
          fg_b: 204,
          bg_r: 0,
          bg_g: 0,
          bg_b: 0,
          flags: 0,
          width: 1,
          hyperlink_id: 0,
          grapheme_len: 0
        });
  }
  parseCellsIntoPool(A, Q) {
    const g = this.memory.buffer, E = new Uint8Array(g, A, Q * K.CELL_SIZE), C = new DataView(g, A, Q * K.CELL_SIZE);
    for (let I = 0; I < Q; I++) {
      const D = I * K.CELL_SIZE, o = this.cellPool[I];
      o.codepoint = C.getUint32(D, !0), o.fg_r = E[D + 4], o.fg_g = E[D + 5], o.fg_b = E[D + 6], o.bg_r = E[D + 7], o.bg_g = E[D + 8], o.bg_b = E[D + 9], o.flags = E[D + 10], o.width = E[D + 11], o.hyperlink_id = C.getUint16(D + 12, !0), o.grapheme_len = E[D + 14];
    }
  }
  /**
   * Get all codepoints for a grapheme cluster at the given position.
   * For most cells this returns a single codepoint, but for complex scripts
   * (Hindi, emoji with ZWJ, etc.) it returns multiple codepoints.
   * @returns Array of codepoints, or null on error
   */
  getGrapheme(A, Q) {
    this.graphemeBuffer || (this.graphemeBufferPtr = this.exports.ghostty_wasm_alloc_u8_array(16 * 4), this.graphemeBuffer = new Uint32Array(this.memory.buffer, this.graphemeBufferPtr, 16));
    const g = this.exports.ghostty_render_state_get_grapheme(
      this.handle,
      A,
      Q,
      this.graphemeBufferPtr,
      16
    );
    if (g < 0)
      return null;
    const E = new Uint32Array(this.memory.buffer, this.graphemeBufferPtr, g);
    return Array.from(E);
  }
  /**
   * Get a string representation of the grapheme at the given position.
   * This properly handles complex scripts like Hindi, emoji with ZWJ, etc.
   */
  getGraphemeString(A, Q) {
    const g = this.getGrapheme(A, Q);
    return !g || g.length === 0 ? " " : String.fromCodePoint(...g);
  }
  /**
   * Get all codepoints for a grapheme cluster in the scrollback buffer.
   * @param offset Scrollback line offset (0 = oldest)
   * @param col Column index
   * @returns Array of codepoints, or null on error
   */
  getScrollbackGrapheme(A, Q) {
    this.graphemeBuffer || (this.graphemeBufferPtr = this.exports.ghostty_wasm_alloc_u8_array(16 * 4), this.graphemeBuffer = new Uint32Array(this.memory.buffer, this.graphemeBufferPtr, 16));
    const g = this.exports.ghostty_terminal_get_scrollback_grapheme(
      this.handle,
      A,
      Q,
      this.graphemeBufferPtr,
      16
    );
    if (g < 0)
      return null;
    const E = new Uint32Array(this.memory.buffer, this.graphemeBufferPtr, g);
    return Array.from(E);
  }
  /**
   * Get a string representation of a grapheme in the scrollback buffer.
   */
  getScrollbackGraphemeString(A, Q) {
    const g = this.getScrollbackGrapheme(A, Q);
    return !g || g.length === 0 ? " " : String.fromCodePoint(...g);
  }
  invalidateBuffers() {
    this.viewportBufferPtr && (this.exports.ghostty_wasm_free_u8_array(this.viewportBufferPtr, this.viewportBufferSize), this.viewportBufferPtr = 0, this.viewportBufferSize = 0), this.graphemeBufferPtr && (this.exports.ghostty_wasm_free_u8_array(this.graphemeBufferPtr, 16 * 4), this.graphemeBufferPtr = 0), this.graphemeBuffer = null;
  }
};
V.CELL_SIZE = 16;
let P = V;
class J {
  constructor() {
    this.listeners = [], this.event = (A) => (this.listeners.push(A), {
      dispose: () => {
        const Q = this.listeners.indexOf(A);
        Q >= 0 && this.listeners.splice(Q, 1);
      }
    });
  }
  fire(A) {
    for (const Q of this.listeners)
      Q(A);
  }
  dispose() {
    this.listeners = [];
  }
}
class v {
  constructor(A) {
    this.bufferChangeEmitter = new J(), this.terminal = A;
  }
  get active() {
    const A = this.terminal.wasmTerm;
    return A ? A.isAlternateScreen() ? this.alternate : this.normal : this.normal;
  }
  get normal() {
    return this._normalBuffer || (this._normalBuffer = new m(this.terminal, "normal")), this._normalBuffer;
  }
  get alternate() {
    return this._alternateBuffer || (this._alternateBuffer = new m(this.terminal, "alternate")), this._alternateBuffer;
  }
  get onBufferChange() {
    return this.bufferChangeEmitter.event;
  }
  /**
   * Internal: Fire buffer change event when screen switches
   * Should be called by Terminal when detecting screen change
   */
  _fireBufferChange(A) {
    this.bufferChangeEmitter.fire(A);
  }
}
class m {
  constructor(A, Q) {
    this.terminal = A, this.bufferType = Q;
    const g = {
      codepoint: 0,
      fg_r: 204,
      fg_g: 204,
      fg_b: 204,
      bg_r: 0,
      bg_g: 0,
      bg_b: 0,
      flags: 0,
      width: 1,
      hyperlink_id: 0,
      grapheme_len: 0
    };
    this.nullCell = new S(g, 0);
  }
  get type() {
    return this.bufferType;
  }
  get cursorX() {
    const A = this.getWasmTerm();
    return A ? A.getCursor().x : 0;
  }
  get cursorY() {
    const A = this.getWasmTerm();
    return A ? A.getCursor().y : 0;
  }
  get viewportY() {
    return 0;
  }
  get baseY() {
    return 0;
  }
  get length() {
    const A = this.getWasmTerm();
    return A ? this.bufferType === "alternate" ? A.rows : A.getScrollbackLength() + A.rows : 0;
  }
  getLine(A) {
    const Q = this.getWasmTerm();
    if (!Q || A < 0 || A >= this.length)
      return;
    const g = Q.getScrollbackLength();
    let E, C, I;
    if (this.bufferType === "normal" && A < g) {
      const D = A;
      E = Q.getScrollbackLine(D), I = !1;
    } else
      C = this.bufferType === "normal" ? A - g : A, E = Q.getLine(C), I = Q.isRowWrapped(C);
    if (E)
      return new j(E, I, Q.cols);
  }
  getNullCell() {
    return this.nullCell;
  }
  getWasmTerm() {
    return this.terminal.wasmTerm;
  }
}
class j {
  constructor(A, Q, g) {
    this.cells = A, this._isWrapped = Q, this._length = g;
  }
  get length() {
    return this._length;
  }
  get isWrapped() {
    return this._isWrapped;
  }
  getCell(A) {
    if (!(A < 0 || A >= this._length))
      return A >= this.cells.length ? new S(
        {
          codepoint: 0,
          fg_r: 204,
          fg_g: 204,
          fg_b: 204,
          bg_r: 0,
          bg_g: 0,
          bg_b: 0,
          flags: 0,
          width: 1,
          hyperlink_id: 0,
          grapheme_len: 0
        },
        A
      ) : new S(this.cells[A], A);
  }
  translateToString(A = !1, Q = 0, g = this._length) {
    const E = Math.max(0, Math.min(Q, this._length)), C = Math.max(E, Math.min(g, this._length));
    let I = "";
    for (let D = E; D < C; D++) {
      const o = this.getCell(D);
      if (o) {
        const w = o.getChars();
        I += w;
      }
    }
    return A && (I = I.trimEnd()), I;
  }
}
class S {
  constructor(A, Q) {
    this.cell = A, this.x = Q;
  }
  getChars() {
    const A = this.cell.codepoint;
    return A === 0 ? "" : A < 0 || A > 1114111 || A >= 55296 && A <= 57343 ? "�" : String.fromCodePoint(A);
  }
  getCode() {
    return this.cell.codepoint;
  }
  getWidth() {
    return this.cell.width;
  }
  getFgColorMode() {
    return -1;
  }
  getBgColorMode() {
    return -1;
  }
  getFgColor() {
    return this.cell.fg_r << 16 | this.cell.fg_g << 8 | this.cell.fg_b;
  }
  getBgColor() {
    return this.cell.bg_r << 16 | this.cell.bg_g << 8 | this.cell.bg_b;
  }
  isBold() {
    return this.cell.flags & G.BOLD ? 1 : 0;
  }
  isItalic() {
    return this.cell.flags & G.ITALIC ? 1 : 0;
  }
  isUnderline() {
    return this.cell.flags & G.UNDERLINE ? 1 : 0;
  }
  isStrikethrough() {
    return this.cell.flags & G.STRIKETHROUGH ? 1 : 0;
  }
  isBlink() {
    return this.cell.flags & G.BLINK ? 1 : 0;
  }
  isInverse() {
    return this.cell.flags & G.INVERSE ? 1 : 0;
  }
  isInvisible() {
    return this.cell.flags & G.INVISIBLE ? 1 : 0;
  }
  isFaint() {
    return this.cell.flags & G.FAINT ? 1 : 0;
  }
  /**
   * Get hyperlink ID for this cell (0 = no link)
   * Used by link detection system
   */
  getHyperlinkId() {
    return this.cell.hyperlink_id;
  }
  /**
   * Get the Unicode codepoint for this cell
   * Used by link detection system
   */
  getCodepoint() {
    return this.cell.codepoint;
  }
  /**
   * Check if cell has dim/faint attribute
   * Added for IBufferCell compatibility
   */
  isDim() {
    return (this.cell.flags & G.FAINT) !== 0;
  }
}
const X = {
  // Letters
  KeyA: i.A,
  KeyB: i.B,
  KeyC: i.C,
  KeyD: i.D,
  KeyE: i.E,
  KeyF: i.F,
  KeyG: i.G,
  KeyH: i.H,
  KeyI: i.I,
  KeyJ: i.J,
  KeyK: i.K,
  KeyL: i.L,
  KeyM: i.M,
  KeyN: i.N,
  KeyO: i.O,
  KeyP: i.P,
  KeyQ: i.Q,
  KeyR: i.R,
  KeyS: i.S,
  KeyT: i.T,
  KeyU: i.U,
  KeyV: i.V,
  KeyW: i.W,
  KeyX: i.X,
  KeyY: i.Y,
  KeyZ: i.Z,
  // Numbers
  Digit1: i.ONE,
  Digit2: i.TWO,
  Digit3: i.THREE,
  Digit4: i.FOUR,
  Digit5: i.FIVE,
  Digit6: i.SIX,
  Digit7: i.SEVEN,
  Digit8: i.EIGHT,
  Digit9: i.NINE,
  Digit0: i.ZERO,
  // Special keys
  Enter: i.ENTER,
  Escape: i.ESCAPE,
  Backspace: i.BACKSPACE,
  Tab: i.TAB,
  Space: i.SPACE,
  // Punctuation
  Minus: i.MINUS,
  Equal: i.EQUAL,
  BracketLeft: i.BRACKET_LEFT,
  BracketRight: i.BRACKET_RIGHT,
  Backslash: i.BACKSLASH,
  Semicolon: i.SEMICOLON,
  Quote: i.QUOTE,
  Backquote: i.GRAVE,
  Comma: i.COMMA,
  Period: i.PERIOD,
  Slash: i.SLASH,
  // Function keys
  CapsLock: i.CAPS_LOCK,
  F1: i.F1,
  F2: i.F2,
  F3: i.F3,
  F4: i.F4,
  F5: i.F5,
  F6: i.F6,
  F7: i.F7,
  F8: i.F8,
  F9: i.F9,
  F10: i.F10,
  F11: i.F11,
  F12: i.F12,
  // Special function keys
  PrintScreen: i.PRINT_SCREEN,
  ScrollLock: i.SCROLL_LOCK,
  Pause: i.PAUSE,
  Insert: i.INSERT,
  Home: i.HOME,
  PageUp: i.PAGE_UP,
  Delete: i.DELETE,
  End: i.END,
  PageDown: i.PAGE_DOWN,
  // Arrow keys
  ArrowRight: i.RIGHT,
  ArrowLeft: i.LEFT,
  ArrowDown: i.DOWN,
  ArrowUp: i.UP,
  // Keypad
  NumLock: i.NUM_LOCK,
  NumpadDivide: i.KP_DIVIDE,
  NumpadMultiply: i.KP_MULTIPLY,
  NumpadSubtract: i.KP_MINUS,
  NumpadAdd: i.KP_PLUS,
  NumpadEnter: i.KP_ENTER,
  Numpad1: i.KP_1,
  Numpad2: i.KP_2,
  Numpad3: i.KP_3,
  Numpad4: i.KP_4,
  Numpad5: i.KP_5,
  Numpad6: i.KP_6,
  Numpad7: i.KP_7,
  Numpad8: i.KP_8,
  Numpad9: i.KP_9,
  Numpad0: i.KP_0,
  NumpadDecimal: i.KP_PERIOD,
  // International
  IntlBackslash: i.INTL_BACKSLASH,
  ContextMenu: i.CONTEXT_MENU,
  // Additional function keys
  F13: i.F13,
  F14: i.F14,
  F15: i.F15,
  F16: i.F16,
  F17: i.F17,
  F18: i.F18,
  F19: i.F19,
  F20: i.F20,
  F21: i.F21,
  F22: i.F22,
  F23: i.F23,
  F24: i.F24
}, z = class y {
  /**
   * Create a new InputHandler
   * @param ghostty - Ghostty instance (for creating KeyEncoder)
   * @param container - DOM element to attach listeners to
   * @param onData - Callback for terminal data (escape sequences to send to PTY)
   * @param onBell - Callback for bell/beep event
   * @param onKey - Optional callback for raw key events
   * @param customKeyEventHandler - Optional custom key event handler
   * @param getMode - Optional callback to query terminal mode state (for application cursor mode)
   * @param onCopy - Optional callback to handle copy (Cmd+C/Ctrl+C with selection)
   * @param inputElement - Optional input element for beforeinput events
   * @param mouseConfig - Optional mouse tracking configuration
   */
  constructor(A, Q, g, E, C, I, D, o, w, s) {
    this.keydownListener = null, this.keypressListener = null, this.pasteListener = null, this.beforeInputListener = null, this.compositionStartListener = null, this.compositionUpdateListener = null, this.compositionEndListener = null, this.mousedownListener = null, this.mouseupListener = null, this.mousemoveListener = null, this.wheelListener = null, this.isComposing = !1, this.isDisposed = !1, this.mouseButtonsPressed = 0, this.lastKeyDownData = null, this.lastKeyDownTime = 0, this.lastPasteData = null, this.lastPasteTime = 0, this.lastPasteSource = null, this.lastCompositionData = null, this.lastCompositionTime = 0, this.lastBeforeInputData = null, this.lastBeforeInputTime = 0, this.encoder = A.createKeyEncoder(), this.container = Q, this.inputElement = w, this.onDataCallback = g, this.onBellCallback = E, this.onKeyCallback = C, this.customKeyEventHandler = I, this.getModeCallback = D, this.onCopyCallback = o, this.mouseConfig = s, this.attach();
  }
  /**
   * Set custom key event handler (for runtime updates)
   */
  setCustomKeyEventHandler(A) {
    this.customKeyEventHandler = A;
  }
  /**
   * Attach keyboard event listeners to container
   */
  attach() {
    typeof this.container.hasAttribute == "function" && typeof this.container.setAttribute == "function" && (this.container.hasAttribute("tabindex") || this.container.setAttribute("tabindex", "0"), this.container.style && (this.container.style.outline = "none")), this.keydownListener = this.handleKeyDown.bind(this), this.container.addEventListener("keydown", this.keydownListener), this.pasteListener = this.handlePaste.bind(this), this.container.addEventListener("paste", this.pasteListener), this.inputElement && this.inputElement !== this.container && this.inputElement.addEventListener("paste", this.pasteListener), this.inputElement && (this.beforeInputListener = this.handleBeforeInput.bind(this), this.inputElement.addEventListener("beforeinput", this.beforeInputListener)), this.compositionStartListener = this.handleCompositionStart.bind(this), this.container.addEventListener("compositionstart", this.compositionStartListener), this.compositionUpdateListener = this.handleCompositionUpdate.bind(this), this.container.addEventListener("compositionupdate", this.compositionUpdateListener), this.compositionEndListener = this.handleCompositionEnd.bind(this), this.container.addEventListener("compositionend", this.compositionEndListener), this.mousedownListener = this.handleMouseDown.bind(this), this.container.addEventListener("mousedown", this.mousedownListener), this.mouseupListener = this.handleMouseUp.bind(this), this.container.addEventListener("mouseup", this.mouseupListener), this.mousemoveListener = this.handleMouseMove.bind(this), this.container.addEventListener("mousemove", this.mousemoveListener), this.wheelListener = this.handleWheel.bind(this), this.container.addEventListener("wheel", this.wheelListener, { passive: !1 });
  }
  /**
   * Map KeyboardEvent.code to USB HID Key enum value
   * @param code - KeyboardEvent.code value
   * @returns Key enum value or null if unmapped
   */
  mapKeyCode(A) {
    return X[A] ?? null;
  }
  /**
   * Extract modifier flags from KeyboardEvent
   * @param event - KeyboardEvent
   * @returns Mods flags
   */
  extractModifiers(A) {
    let Q = r.NONE;
    return A.shiftKey && (Q |= r.SHIFT), A.ctrlKey && (Q |= r.CTRL), A.altKey && (Q |= r.ALT), A.metaKey && (Q |= r.SUPER), Q;
  }
  /**
   * Check if this is a printable character with no special modifiers
   * @param event - KeyboardEvent
   * @returns true if printable character
   */
  isPrintableCharacter(A) {
    return A.ctrlKey && !A.altKey || A.altKey && !A.ctrlKey || A.metaKey ? !1 : A.key.length === 1;
  }
  /**
   * Handle keydown event
   * @param event - KeyboardEvent
   */
  handleKeyDown(A) {
    if (this.isDisposed || this.isComposing || A.isComposing || A.keyCode === 229)
      return;
    if (this.onKeyCallback && this.onKeyCallback({ key: A.key, domEvent: A }), this.customKeyEventHandler && this.customKeyEventHandler(A)) {
      A.preventDefault();
      return;
    }
    if ((A.ctrlKey || A.metaKey) && A.code === "KeyV")
      return;
    if (A.metaKey && A.code === "KeyC") {
      this.onCopyCallback && this.onCopyCallback() && A.preventDefault();
      return;
    }
    if (this.isPrintableCharacter(A)) {
      A.preventDefault(), this.onDataCallback(A.key), this.recordKeyDownData(A.key);
      return;
    }
    const Q = this.mapKeyCode(A.code);
    if (Q === null)
      return;
    const g = this.extractModifiers(A);
    if (g === r.NONE || g === r.SHIFT) {
      let C = null;
      switch (Q) {
        case i.ENTER:
          C = "\r";
          break;
        case i.TAB:
          g === r.SHIFT ? C = "\x1B[Z" : C = "	";
          break;
        case i.BACKSPACE:
          C = "";
          break;
        case i.ESCAPE:
          C = "\x1B";
          break;
        case i.HOME:
          C = "\x1B[H";
          break;
        case i.END:
          C = "\x1B[F";
          break;
        case i.INSERT:
          C = "\x1B[2~";
          break;
        case i.DELETE:
          C = "\x1B[3~";
          break;
        case i.PAGE_UP:
          C = "\x1B[5~";
          break;
        case i.PAGE_DOWN:
          C = "\x1B[6~";
          break;
        case i.F1:
          C = "\x1BOP";
          break;
        case i.F2:
          C = "\x1BOQ";
          break;
        case i.F3:
          C = "\x1BOR";
          break;
        case i.F4:
          C = "\x1BOS";
          break;
        case i.F5:
          C = "\x1B[15~";
          break;
        case i.F6:
          C = "\x1B[17~";
          break;
        case i.F7:
          C = "\x1B[18~";
          break;
        case i.F8:
          C = "\x1B[19~";
          break;
        case i.F9:
          C = "\x1B[20~";
          break;
        case i.F10:
          C = "\x1B[21~";
          break;
        case i.F11:
          C = "\x1B[23~";
          break;
        case i.F12:
          C = "\x1B[24~";
          break;
      }
      if (C !== null) {
        A.preventDefault(), this.onDataCallback(C), this.recordKeyDownData(C);
        return;
      }
    }
    const E = u.PRESS;
    try {
      if (this.getModeCallback) {
        const w = this.getModeCallback(1);
        this.encoder.setOption(H.CURSOR_KEY_APPLICATION, w);
      }
      const C = A.key.length === 1 && A.key.charCodeAt(0) < 128 ? A.key.toLowerCase() : void 0, I = this.encoder.encode({
        action: E,
        key: Q,
        mods: g,
        utf8: C
      }), o = new TextDecoder().decode(I);
      A.preventDefault(), A.stopPropagation(), o.length > 0 && (this.onDataCallback(o), this.recordKeyDownData(o));
    } catch (C) {
      console.warn("Failed to encode key:", A.code, C);
    }
  }
  /**
   * Handle paste event from clipboard
   * @param event - ClipboardEvent
   */
  handlePaste(A) {
    if (this.isDisposed)
      return;
    A.preventDefault(), A.stopPropagation();
    const Q = A.clipboardData;
    if (!Q) {
      console.warn("No clipboard data available");
      return;
    }
    const g = Q.getData("text/plain");
    if (!g) {
      console.warn("No text in clipboard");
      return;
    }
    this.shouldIgnorePasteEvent(g, "paste") || (this.emitPasteData(g), this.recordPasteData(g, "paste"));
  }
  /**
   * Handle beforeinput event (mobile/IME input)
   * @param event - InputEvent
   */
  handleBeforeInput(A) {
    if (this.isDisposed || this.isComposing || A.isComposing)
      return;
    const Q = A.inputType, g = A.data ?? "";
    let E = null;
    switch (Q) {
      case "insertText":
      case "insertReplacementText":
        E = g.length > 0 ? g.replace(/\n/g, "\r") : null;
        break;
      case "insertLineBreak":
      case "insertParagraph":
        E = "\r";
        break;
      case "deleteContentBackward":
        E = "";
        break;
      case "deleteContentForward":
        E = "\x1B[3~";
        break;
      case "insertFromPaste":
        if (!g)
          return;
        if (this.shouldIgnorePasteEvent(g, "beforeinput")) {
          A.preventDefault(), A.stopPropagation();
          return;
        }
        A.preventDefault(), A.stopPropagation(), this.emitPasteData(g), this.recordPasteData(g, "beforeinput");
        return;
      default:
        return;
    }
    if (E) {
      if (this.shouldIgnoreBeforeInput(E)) {
        A.preventDefault(), A.stopPropagation();
        return;
      }
      if (g && this.shouldIgnoreBeforeInputFromComposition(g)) {
        A.preventDefault(), A.stopPropagation();
        return;
      }
      A.preventDefault(), A.stopPropagation(), this.onDataCallback(E), g && this.recordBeforeInputData(g);
    }
  }
  /**
   * Handle compositionstart event
   */
  handleCompositionStart(A) {
    this.isDisposed || (this.isComposing = !0);
  }
  /**
   * Handle compositionupdate event
   */
  handleCompositionUpdate(A) {
    this.isDisposed;
  }
  /**
   * Handle compositionend event
   */
  handleCompositionEnd(A) {
    if (this.isDisposed)
      return;
    this.isComposing = !1;
    const Q = A.data;
    if (Q && Q.length > 0) {
      if (this.shouldIgnoreCompositionEnd(Q)) {
        this.cleanupCompositionTextNodes();
        return;
      }
      this.onDataCallback(Q), this.recordCompositionData(Q);
    }
    this.cleanupCompositionTextNodes();
  }
  /**
   * Cleanup text nodes in container after composition
   */
  cleanupCompositionTextNodes() {
    if (this.container && this.container.childNodes)
      for (let A = this.container.childNodes.length - 1; A >= 0; A--) {
        const Q = this.container.childNodes[A];
        Q.nodeType === 3 && this.container.removeChild(Q);
      }
  }
  // ==========================================================================
  // Mouse Event Handling (for terminal mouse tracking)
  // ==========================================================================
  /**
   * Convert pixel coordinates to terminal cell coordinates
   */
  pixelToCell(A) {
    if (!this.mouseConfig)
      return null;
    const Q = this.mouseConfig.getCellDimensions(), g = this.mouseConfig.getCanvasOffset();
    if (Q.width <= 0 || Q.height <= 0)
      return null;
    const E = A.clientX - g.left, C = A.clientY - g.top, I = Math.floor(E / Q.width) + 1, D = Math.floor(C / Q.height) + 1;
    return {
      col: Math.max(1, I),
      row: Math.max(1, D)
    };
  }
  /**
   * Get modifier flags for mouse event
   */
  getMouseModifiers(A) {
    let Q = 0;
    return A.shiftKey && (Q |= 4), A.metaKey && (Q |= 8), A.ctrlKey && (Q |= 16), Q;
  }
  /**
   * Encode mouse event as SGR sequence
   * SGR format: \x1b[<Btn;Col;RowM (press/motion) or \x1b[<Btn;Col;Rowm (release)
   */
  encodeMouseSGR(A, Q, g, E, C) {
    return `\x1B[<${A + C};${Q};${g}${E ? "m" : "M"}`;
  }
  /**
   * Encode mouse event as X10/normal sequence (legacy format)
   * Format: \x1b[M<Btn+32><Col+32><Row+32>
   */
  encodeMouseX10(A, Q, g, E) {
    const C = A + E + 32, I = String.fromCharCode(Math.min(Q + 32, 255)), D = String.fromCharCode(Math.min(g + 32, 255));
    return `\x1B[M${String.fromCharCode(C)}${I}${D}`;
  }
  /**
   * Send mouse event to terminal
   */
  sendMouseEvent(A, Q, g, E, C) {
    var w, s;
    const I = this.getMouseModifiers(C), D = ((s = (w = this.mouseConfig) == null ? void 0 : w.hasSgrMouseMode) == null ? void 0 : s.call(w)) ?? !0;
    let o;
    if (D)
      o = this.encodeMouseSGR(A, Q, g, E, I);
    else {
      const h = E ? 3 : A;
      o = this.encodeMouseX10(h, Q, g, I);
    }
    this.onDataCallback(o);
  }
  /**
   * Handle mousedown event
   */
  handleMouseDown(A) {
    var E;
    if (this.isDisposed || !((E = this.mouseConfig) != null && E.hasMouseTracking()))
      return;
    const Q = this.pixelToCell(A);
    if (!Q)
      return;
    const g = A.button;
    this.mouseButtonsPressed |= 1 << g, this.sendMouseEvent(g, Q.col, Q.row, !1, A);
  }
  /**
   * Handle mouseup event
   */
  handleMouseUp(A) {
    var E;
    if (this.isDisposed || !((E = this.mouseConfig) != null && E.hasMouseTracking()))
      return;
    const Q = this.pixelToCell(A);
    if (!Q)
      return;
    const g = A.button;
    this.mouseButtonsPressed &= ~(1 << g), this.sendMouseEvent(g, Q.col, Q.row, !0, A);
  }
  /**
   * Handle mousemove event
   */
  handleMouseMove(A) {
    var I, D, o;
    if (this.isDisposed || !((I = this.mouseConfig) != null && I.hasMouseTracking()))
      return;
    const Q = ((D = this.getModeCallback) == null ? void 0 : D.call(this, 1002)) ?? !1, g = ((o = this.getModeCallback) == null ? void 0 : o.call(this, 1003)) ?? !1;
    if (!Q && !g || Q && !g && this.mouseButtonsPressed === 0)
      return;
    const E = this.pixelToCell(A);
    if (!E)
      return;
    let C = 32;
    this.mouseButtonsPressed & 1 ? C += 0 : this.mouseButtonsPressed & 2 ? C += 1 : this.mouseButtonsPressed & 4 && (C += 2), this.sendMouseEvent(C, E.col, E.row, !1, A);
  }
  /**
   * Handle wheel event (scroll)
   */
  handleWheel(A) {
    var E;
    if (this.isDisposed || !((E = this.mouseConfig) != null && E.hasMouseTracking()))
      return;
    const Q = this.pixelToCell(A);
    if (!Q)
      return;
    const g = A.deltaY < 0 ? 64 : 65;
    this.sendMouseEvent(g, Q.col, Q.row, !1, A), A.preventDefault();
  }
  /**
   * Emit paste data with bracketed paste support
   */
  emitPasteData(A) {
    var g;
    ((g = this.getModeCallback) == null ? void 0 : g.call(this, 2004)) ?? !1 ? this.onDataCallback("\x1B[200~" + A + "\x1B[201~") : this.onDataCallback(A);
  }
  /**
   * Record keydown data for beforeinput de-duplication
   */
  recordKeyDownData(A) {
    this.lastKeyDownData = A, this.lastKeyDownTime = this.getNow();
  }
  /**
   * Record paste data for beforeinput de-duplication
   */
  recordPasteData(A, Q) {
    this.lastPasteData = A, this.lastPasteTime = this.getNow(), this.lastPasteSource = Q;
  }
  /**
   * Check if beforeinput should be ignored due to a recent keydown
   */
  shouldIgnoreBeforeInput(A) {
    if (!this.lastKeyDownData)
      return !1;
    const g = this.getNow() - this.lastKeyDownTime < y.BEFORE_INPUT_IGNORE_MS && this.lastKeyDownData === A;
    return this.lastKeyDownData = null, g;
  }
  /**
   * Check if beforeinput text should be ignored due to a recent composition end
   */
  shouldIgnoreBeforeInputFromComposition(A) {
    if (!this.lastCompositionData)
      return !1;
    const g = this.getNow() - this.lastCompositionTime < y.BEFORE_INPUT_IGNORE_MS && this.lastCompositionData === A;
    return g && (this.lastCompositionData = null), g;
  }
  /**
   * Check if composition end should be ignored due to a recent beforeinput text
   */
  shouldIgnoreCompositionEnd(A) {
    if (!this.lastBeforeInputData)
      return !1;
    const g = this.getNow() - this.lastBeforeInputTime < y.BEFORE_INPUT_IGNORE_MS && this.lastBeforeInputData === A;
    return g && (this.lastBeforeInputData = null), g;
  }
  /**
   * Record beforeinput text for composition de-duplication
   */
  recordBeforeInputData(A) {
    this.lastBeforeInputData = A, this.lastBeforeInputTime = this.getNow();
  }
  /**
   * Record composition end data for beforeinput de-duplication
   */
  recordCompositionData(A) {
    this.lastCompositionData = A, this.lastCompositionTime = this.getNow();
  }
  /**
   * Check if paste should be ignored due to a recent paste event from another source
   */
  shouldIgnorePasteEvent(A, Q) {
    if (!this.lastPasteData || this.lastPasteSource === Q)
      return !1;
    const E = this.getNow() - this.lastPasteTime < y.BEFORE_INPUT_IGNORE_MS && this.lastPasteData === A;
    return E && (this.lastPasteData = null, this.lastPasteSource = null), E;
  }
  /**
   * Get current time in milliseconds
   */
  getNow() {
    return typeof performance < "u" && typeof performance.now == "function" ? performance.now() : Date.now();
  }
  /**
   * Dispose the InputHandler and remove event listeners
   */
  dispose() {
    this.isDisposed || (this.keydownListener && (this.container.removeEventListener("keydown", this.keydownListener), this.keydownListener = null), this.keypressListener && (this.container.removeEventListener("keypress", this.keypressListener), this.keypressListener = null), this.pasteListener && (this.container.removeEventListener("paste", this.pasteListener), this.inputElement && this.inputElement !== this.container && this.inputElement.removeEventListener("paste", this.pasteListener), this.pasteListener = null), this.beforeInputListener && this.inputElement && (this.inputElement.removeEventListener("beforeinput", this.beforeInputListener), this.beforeInputListener = null), this.compositionStartListener && (this.container.removeEventListener("compositionstart", this.compositionStartListener), this.compositionStartListener = null), this.compositionUpdateListener && (this.container.removeEventListener("compositionupdate", this.compositionUpdateListener), this.compositionUpdateListener = null), this.compositionEndListener && (this.container.removeEventListener("compositionend", this.compositionEndListener), this.compositionEndListener = null), this.mousedownListener && (this.container.removeEventListener("mousedown", this.mousedownListener), this.mousedownListener = null), this.mouseupListener && (this.container.removeEventListener("mouseup", this.mouseupListener), this.mouseupListener = null), this.mousemoveListener && (this.container.removeEventListener("mousemove", this.mousemoveListener), this.mousemoveListener = null), this.wheelListener && (this.container.removeEventListener("wheel", this.wheelListener), this.wheelListener = null), this.isDisposed = !0);
  }
  /**
   * Check if handler is disposed
   */
  isActive() {
    return !this.isDisposed;
  }
};
z.BEFORE_INPUT_IGNORE_MS = 100;
let _ = z;
class $ {
  // Terminal instance for buffer access
  constructor(A) {
    this.terminal = A, this.providers = [], this.linkCache = /* @__PURE__ */ new Map(), this.scannedRows = /* @__PURE__ */ new Set();
  }
  /**
   * Register a link provider
   */
  registerProvider(A) {
    this.providers.push(A), this.invalidateCache();
  }
  /**
   * Get link at the specified buffer position
   * @param col Column (0-based)
   * @param row Absolute row in buffer (0-based)
   * @returns Link at position, or undefined if none
   */
  async getLinkAt(A, Q) {
    const g = this.terminal.buffer.active.getLine(Q);
    if (!(!g || A < 0 || A >= g.length || !g.getCell(A))) {
      for (const C of this.linkCache.values())
        if (this.isPositionInLink(A, Q, C))
          return C;
      this.scannedRows.has(Q) || await this.scanRow(Q);
      for (const C of this.linkCache.values())
        if (this.isPositionInLink(A, Q, C))
          return C;
    }
  }
  /**
   * Scan a row for links using all registered providers
   */
  async scanRow(A) {
    this.scannedRows.add(A);
    const Q = [];
    for (const g of this.providers) {
      const E = await new Promise((C) => {
        g.provideLinks(A, C);
      });
      E && Q.push(...E);
    }
    for (const g of Q)
      this.cacheLink(g);
  }
  /**
   * Cache a link for fast lookup
   *
   * Note: We cache by position range, not hyperlink_id, because the WASM
   * returns hyperlink_id as a boolean (0 or 1), not a unique identifier.
   * The actual unique identifier is the URI which is retrieved separately.
   */
  cacheLink(A) {
    const { start: Q, end: g } = A.range, E = `r${Q.y}:${Q.x}-${g.x}`;
    this.linkCache.has(E) || this.linkCache.set(E, A);
  }
  /**
   * Check if a position is within a link's range
   */
  isPositionInLink(A, Q, g) {
    const { start: E, end: C } = g.range;
    return Q < E.y || Q > C.y ? !1 : E.y === C.y ? A >= E.x && A <= C.x : Q === E.y ? A >= E.x : Q === C.y ? A <= C.x : !0;
  }
  /**
   * Invalidate cache when terminal content changes
   * Should be called on terminal write, resize, or clear
   */
  invalidateCache() {
    this.linkCache.clear(), this.scannedRows.clear();
  }
  /**
   * Invalidate cache for specific rows
   * Used when only part of the terminal changed
   */
  invalidateRows(A, Q) {
    for (let E = A; E <= Q; E++)
      this.scannedRows.delete(E);
    const g = [];
    for (const [E, C] of this.linkCache.entries()) {
      const { start: I, end: D } = C.range;
      (I.y >= A && I.y <= Q || D.y >= A && D.y <= Q || I.y < A && D.y > Q) && g.push(E);
    }
    for (const E of g)
      this.linkCache.delete(E);
  }
  /**
   * Dispose and cleanup
   */
  dispose() {
    var A;
    this.linkCache.clear(), this.scannedRows.clear();
    for (const Q of this.providers)
      (A = Q.dispose) == null || A.call(Q);
    this.providers = [];
  }
}
class AA {
  constructor(A) {
    this.terminal = A;
  }
  /**
   * Provide all OSC 8 links on the given row
   * Note: This may return links that span multiple rows
   */
  provideLinks(A, Q) {
    const g = [], E = /* @__PURE__ */ new Set(), C = this.terminal.buffer.active.getLine(A);
    if (!C) {
      Q(void 0);
      return;
    }
    for (let I = 0; I < C.length; I++) {
      if (E.has(I))
        continue;
      const D = C.getCell(I);
      if (!D || D.getHyperlinkId() === 0 || !this.terminal.wasmTerm)
        continue;
      const w = this.terminal.wasmTerm.getScrollbackLength(), s = A - w;
      let h;
      if (s < 0 ? h = this.terminal.wasmTerm.getScrollbackHyperlinkUri(A, I) : h = this.terminal.wasmTerm.getHyperlinkUri(s, I), h) {
        let N = I;
        for (let t = I + 1; t < C.length; t++) {
          const a = C.getCell(t);
          if (!a || a.getHyperlinkId() === 0 || (s < 0 ? this.terminal.wasmTerm.getScrollbackHyperlinkUri(A, t) : this.terminal.wasmTerm.getHyperlinkUri(s, t)) !== h)
            break;
          N = t;
        }
        for (let t = I; t <= N; t++)
          E.add(t);
        const k = {
          start: { x: I, y: A },
          end: { x: N, y: A }
        };
        g.push({
          text: h,
          range: k,
          activate: (t) => {
            (t.ctrlKey || t.metaKey) && void 0;
          }
        });
      }
    }
    Q(g.length > 0 ? g : void 0);
  }
  /**
   * Find the full extent of a link by scanning for contiguous cells
   * with the same hyperlink_id. Handles multi-line links.
   */
  findLinkRange(A, Q, g) {
    const E = this.terminal.buffer.active;
    let C = Q, I = g;
    for (; I > 0; ) {
      const s = E.getLine(C);
      if (!s)
        break;
      const h = s.getCell(I - 1);
      if (!h || h.getHyperlinkId() !== A)
        break;
      I--;
    }
    if (I === 0 && C > 0) {
      let s = C - 1;
      for (; s >= 0; ) {
        const h = E.getLine(s);
        if (!h || h.length === 0)
          break;
        const N = h.getCell(h.length - 1);
        if (!N || N.getHyperlinkId() !== A)
          break;
        C = s, I = 0;
        for (let k = h.length - 1; k >= 0; k--) {
          const t = h.getCell(k);
          if (!t || t.getHyperlinkId() !== A) {
            I = k + 1;
            break;
          }
        }
        if (I === 0)
          s--;
        else
          break;
      }
    }
    let D = Q, o = g;
    const w = E.getLine(D);
    if (w) {
      for (; o < w.length - 1; ) {
        const s = w.getCell(o + 1);
        if (!s || s.getHyperlinkId() !== A)
          break;
        o++;
      }
      if (o === w.length - 1) {
        let s = D + 1;
        const h = E.length;
        for (; s < h; ) {
          const N = E.getLine(s);
          if (!N || N.length === 0)
            break;
          const k = N.getCell(0);
          if (!k || k.getHyperlinkId() !== A)
            break;
          D = s, o = 0;
          for (let t = 0; t < N.length; t++) {
            const a = N.getCell(t);
            if (!a)
              break;
            if (a.getHyperlinkId() !== A) {
              o = t - 1;
              break;
            }
            o = t;
          }
          if (o === N.length - 1)
            s++;
          else
            break;
        }
      }
    }
    return {
      start: { x: I, y: C },
      end: { x: o, y: D }
    };
  }
  dispose() {
  }
}
const p = class Y {
  constructor(A) {
    this.terminal = A;
  }
  /**
   * Provide all regex-detected URLs on the given row
   */
  provideLinks(A, Q) {
    const g = [], E = this.terminal.buffer.active.getLine(A);
    if (!E) {
      Q(void 0);
      return;
    }
    const C = this.lineToText(E);
    Y.URL_REGEX.lastIndex = 0;
    let I = Y.URL_REGEX.exec(C);
    for (; I !== null; ) {
      let D = I[0];
      const o = I.index;
      let w = I.index + D.length - 1;
      const s = D.replace(Y.TRAILING_PUNCTUATION, "");
      s.length < D.length && (D = s, w = o + D.length - 1), D.length > 8 && g.push({
        text: D,
        range: {
          start: { x: o, y: A },
          end: { x: w, y: A }
        },
        activate: (h) => {
          (h.ctrlKey || h.metaKey) && void 0;
        }
      }), I = Y.URL_REGEX.exec(C);
    }
    Q(g.length > 0 ? g : void 0);
  }
  /**
   * Convert a buffer line to plain text string
   */
  lineToText(A) {
    const Q = [];
    for (let g = 0; g < A.length; g++) {
      const E = A.getCell(g);
      if (!E) {
        Q.push(" ");
        continue;
      }
      const C = E.getCodepoint();
      C === 0 || C < 32 ? Q.push(" ") : Q.push(String.fromCodePoint(C));
    }
    return Q.join("");
  }
  dispose() {
  }
};
p.URL_REGEX = /(?:https?:\/\/|mailto:|ftp:\/\/|ssh:\/\/|git:\/\/|tel:|magnet:|gemini:\/\/|gopher:\/\/|news:)[\w\-.~:\/?#@!$&*+,;=%]+/gi;
p.TRAILING_PUNCTUATION = /[.,;!?)\]]+$/;
let QA = p;
const b = {
  foreground: "#d4d4d4",
  background: "#1e1e1e",
  cursor: "#ffffff",
  cursorAccent: "#1e1e1e",
  // Selection colors: solid colors that replace cell bg/fg when selected
  // Using Ghostty's approach: selection bg = default fg, selection fg = default bg
  selectionBackground: "#d4d4d4",
  selectionForeground: "#1e1e1e",
  black: "#000000",
  red: "#cd3131",
  green: "#0dbc79",
  yellow: "#e5e510",
  blue: "#2472c8",
  magenta: "#bc3fbc",
  cyan: "#11a8cd",
  white: "#e5e5e5",
  brightBlack: "#666666",
  brightRed: "#f14c4c",
  brightGreen: "#23d18b",
  brightYellow: "#f5f543",
  brightBlue: "#3b8eea",
  brightMagenta: "#d670d6",
  brightCyan: "#29b8db",
  brightWhite: "#ffffff"
};
class BA {
  constructor(A, Q = {}) {
    this.cursorVisible = !0, this.lastCursorPosition = { x: 0, y: 0 }, this.lastViewportY = 0, this.currentBuffer = null, this.currentSelectionCoords = null, this.hoveredHyperlinkId = 0, this.previousHoveredHyperlinkId = 0, this.hoveredLinkRange = null, this.previousHoveredLinkRange = null, this.canvas = A;
    const g = A.getContext("2d", { alpha: !0 });
    if (!g)
      throw new Error("Failed to get 2D rendering context");
    this.ctx = g, this.fontSize = Q.fontSize ?? 15, this.fontFamily = Q.fontFamily ?? "monospace", this.cursorStyle = Q.cursorStyle ?? "block", this.cursorBlink = Q.cursorBlink ?? !1, this.theme = { ...b, ...Q.theme }, this.devicePixelRatio = Q.devicePixelRatio ?? window.devicePixelRatio ?? 1, this.palette = [
      this.theme.black,
      this.theme.red,
      this.theme.green,
      this.theme.yellow,
      this.theme.blue,
      this.theme.magenta,
      this.theme.cyan,
      this.theme.white,
      this.theme.brightBlack,
      this.theme.brightRed,
      this.theme.brightGreen,
      this.theme.brightYellow,
      this.theme.brightBlue,
      this.theme.brightMagenta,
      this.theme.brightCyan,
      this.theme.brightWhite
    ], this.metrics = this.measureFont(), this.cursorBlink && this.startCursorBlink();
  }
  // ==========================================================================
  // Font Metrics Measurement
  // ==========================================================================
  measureFont() {
    const Q = document.createElement("canvas").getContext("2d");
    Q.font = `${this.fontSize}px ${this.fontFamily}`;
    const g = Q.measureText("M"), E = Math.ceil(g.width), C = g.actualBoundingBoxAscent || this.fontSize * 0.8, I = g.actualBoundingBoxDescent || this.fontSize * 0.2, D = Math.ceil(C + I) + 2, o = Math.ceil(C) + 1;
    return { width: E, height: D, baseline: o };
  }
  /**
   * Remeasure font metrics (call after font loads or changes)
   */
  remeasureFont() {
    this.metrics = this.measureFont();
  }
  // ==========================================================================
  // Color Conversion
  // ==========================================================================
  rgbToCSS(A, Q, g) {
    return `rgb(${A}, ${Q}, ${g})`;
  }
  // ==========================================================================
  // Canvas Sizing
  // ==========================================================================
  /**
   * Resize canvas to fit terminal dimensions
   */
  resize(A, Q) {
    const g = A * this.metrics.width + IA, E = Q * this.metrics.height;
    this.canvas.style.width = `${g}px`, this.canvas.style.height = `${E}px`, this.canvas.width = g * this.devicePixelRatio, this.canvas.height = E * this.devicePixelRatio, this.ctx.scale(this.devicePixelRatio, this.devicePixelRatio), this.ctx.textBaseline = "alphabetic", this.ctx.textAlign = "left", this.ctx.fillStyle = this.theme.background, this.ctx.fillRect(0, 0, g, E);
  }
  // ==========================================================================
  // Main Rendering
  // ==========================================================================
  /**
   * Render the terminal buffer to canvas
   */
  render(A, Q = !1, g = 0, E, C = 1) {
    var U;
    this.currentBuffer = A;
    const I = A.getCursor(), D = A.getDimensions(), o = E ? E.getScrollbackLength() : 0;
    (U = A.needsFullRedraw) != null && U.call(A) && (Q = !0), (this.canvas.width !== Math.floor((D.cols * this.metrics.width + IA) * this.devicePixelRatio) || this.canvas.height !== Math.floor(D.rows * this.metrics.height * this.devicePixelRatio)) && (this.resize(D.cols, D.rows), Q = !0), g !== this.lastViewportY && (Q = !0, this.lastViewportY = g);
    const s = I.x !== this.lastCursorPosition.x || I.y !== this.lastCursorPosition.y;
    if (s || this.cursorBlink) {
      if (!Q && !A.isRowDirty(I.y)) {
        const M = A.getLine(I.y);
        M && this.renderLine(M, I.y, D.cols);
      }
      if (s && this.lastCursorPosition.y !== I.y && !Q && !A.isRowDirty(this.lastCursorPosition.y)) {
        const M = A.getLine(this.lastCursorPosition.y);
        M && this.renderLine(M, this.lastCursorPosition.y, D.cols);
      }
    }
    const h = this.selectionManager && this.selectionManager.hasSelection(), N = /* @__PURE__ */ new Set();
    if (this.currentSelectionCoords = h ? this.selectionManager.getSelectionCoords() : null, this.currentSelectionCoords) {
      const M = this.currentSelectionCoords;
      for (let c = M.startRow; c <= M.endRow; c++)
        N.add(c);
    }
    if (this.selectionManager) {
      const M = this.selectionManager.getDirtySelectionRows();
      if (M.size > 0) {
        for (const c of M)
          N.add(c);
        this.selectionManager.clearDirtySelectionRows();
      }
    }
    const k = /* @__PURE__ */ new Set(), t = this.hoveredHyperlinkId !== this.previousHoveredHyperlinkId, a = JSON.stringify(this.hoveredLinkRange) !== JSON.stringify(this.previousHoveredLinkRange);
    if (t) {
      for (let M = 0; M < D.rows; M++) {
        let c = null;
        if (g > 0)
          if (M < g && E) {
            const F = o - Math.floor(g) + M;
            c = E.getScrollbackLine(F);
          } else {
            const F = M - Math.floor(g);
            c = A.getLine(F);
          }
        else
          c = A.getLine(M);
        if (c) {
          for (const F of c)
            if (F.hyperlink_id === this.hoveredHyperlinkId || F.hyperlink_id === this.previousHoveredHyperlinkId) {
              k.add(M);
              break;
            }
        }
      }
      this.previousHoveredHyperlinkId = this.hoveredHyperlinkId;
    }
    if (a) {
      if (this.previousHoveredLinkRange)
        for (let M = this.previousHoveredLinkRange.startY; M <= this.previousHoveredLinkRange.endY; M++)
          k.add(M);
      if (this.hoveredLinkRange)
        for (let M = this.hoveredLinkRange.startY; M <= this.hoveredLinkRange.endY; M++)
          k.add(M);
      this.previousHoveredLinkRange = this.hoveredLinkRange;
    }
    const e = /* @__PURE__ */ new Set();
    for (let M = 0; M < D.rows; M++)
      (g > 0 ? !0 : Q || A.isRowDirty(M) || N.has(M) || k.has(M)) && (e.add(M), M > 0 && e.add(M - 1), M < D.rows - 1 && e.add(M + 1));
    for (let M = 0; M < D.rows; M++) {
      if (!e.has(M))
        continue;
      let c = null;
      if (g > 0)
        if (M < g && E) {
          const F = o - Math.floor(g) + M;
          c = E.getScrollbackLine(F);
        } else {
          const F = g > 0 ? M - Math.floor(g) : M;
          c = A.getLine(F);
        }
      else
        c = A.getLine(M);
      c && this.renderLine(c, M, D.cols);
    }
    g === 0 && I.visible && this.cursorVisible && this.renderCursor(I.x, I.y), E && C > 0 && this.renderScrollbar(g, o, D.rows, C), this.lastCursorPosition = { x: I.x, y: I.y }, A.clearDirty();
  }
  /**
   * Render a single line using two-pass approach:
   * 1. First pass: Draw all cell backgrounds
   * 2. Second pass: Draw all cell text and decorations
   *
   * This two-pass approach is necessary for proper rendering of complex scripts
   * like Devanagari where diacritics (like vowel sign ि) can extend LEFT of the
   * base character into the previous cell's visual area. If we draw backgrounds
   * and text in a single pass (cell by cell), the background of cell N would
   * cover any left-extending portions of graphemes from cell N-1.
   */
  renderLine(A, Q, g) {
    const E = Q * this.metrics.height, C = g * this.metrics.width;
    this.ctx.clearRect(0, E, C, this.metrics.height), this.ctx.fillStyle = this.theme.background, this.ctx.fillRect(0, E, C, this.metrics.height);
    for (let I = 0; I < A.length; I++) {
      const D = A[I];
      D.width !== 0 && this.renderCellBackground(D, I, Q);
    }
    for (let I = 0; I < A.length; I++) {
      const D = A[I];
      D.width !== 0 && this.renderCellText(D, I, Q);
    }
  }
  /**
   * Render a cell's background only (Pass 1 of two-pass rendering)
   * Selection highlighting is integrated here to avoid z-order issues with
   * complex glyphs (like Devanagari) that extend outside their cell bounds.
   */
  renderCellBackground(A, Q, g) {
    const E = Q * this.metrics.width, C = g * this.metrics.height, I = this.metrics.width * A.width;
    if (this.isInSelection(Q, g)) {
      this.ctx.fillStyle = this.theme.selectionBackground, this.ctx.fillRect(E, C, I, this.metrics.height);
      return;
    }
    let o = A.bg_r, w = A.bg_g, s = A.bg_b;
    A.flags & G.INVERSE && (o = A.fg_r, w = A.fg_g, s = A.fg_b), o === 0 && w === 0 && s === 0 || (this.ctx.fillStyle = this.rgbToCSS(o, w, s), this.ctx.fillRect(E, C, I, this.metrics.height));
  }
  /**
   * Render a cell's text and decorations (Pass 2 of two-pass rendering)
   * Selection foreground color is applied here to match the selection background.
   */
  renderCellText(A, Q, g, E) {
    var k;
    const C = Q * this.metrics.width, I = g * this.metrics.height, D = this.metrics.width * A.width;
    if (A.flags & G.INVISIBLE)
      return;
    const o = this.isInSelection(Q, g);
    let w = "";
    if (A.flags & G.ITALIC && (w += "italic "), A.flags & G.BOLD && (w += "bold "), this.ctx.font = `${w}${this.fontSize}px ${this.fontFamily}`, E)
      this.ctx.fillStyle = E;
    else if (o)
      this.ctx.fillStyle = this.theme.selectionForeground;
    else {
      let t = A.fg_r, a = A.fg_g, e = A.fg_b;
      A.flags & G.INVERSE && (t = A.bg_r, a = A.bg_g, e = A.bg_b), this.ctx.fillStyle = this.rgbToCSS(t, a, e);
    }
    A.flags & G.FAINT && (this.ctx.globalAlpha = 0.5);
    const s = C, h = I + this.metrics.baseline;
    let N;
    if (A.grapheme_len > 0 && ((k = this.currentBuffer) != null && k.getGraphemeString) ? N = this.currentBuffer.getGraphemeString(g, Q) : N = String.fromCodePoint(A.codepoint || 32), this.ctx.fillText(N, s, h), A.flags & G.FAINT && (this.ctx.globalAlpha = 1), A.flags & G.UNDERLINE) {
      const t = I + this.metrics.baseline + 2;
      this.ctx.strokeStyle = this.ctx.fillStyle, this.ctx.lineWidth = 1, this.ctx.beginPath(), this.ctx.moveTo(C, t), this.ctx.lineTo(C + D, t), this.ctx.stroke();
    }
    if (A.flags & G.STRIKETHROUGH) {
      const t = I + this.metrics.height / 2;
      this.ctx.strokeStyle = this.ctx.fillStyle, this.ctx.lineWidth = 1, this.ctx.beginPath(), this.ctx.moveTo(C, t), this.ctx.lineTo(C + D, t), this.ctx.stroke();
    }
    if (A.hyperlink_id > 0 && A.hyperlink_id === this.hoveredHyperlinkId) {
      const a = I + this.metrics.baseline + 2;
      this.ctx.strokeStyle = "#4A90E2", this.ctx.lineWidth = 1, this.ctx.beginPath(), this.ctx.moveTo(C, a), this.ctx.lineTo(C + D, a), this.ctx.stroke();
    }
    if (this.hoveredLinkRange) {
      const t = this.hoveredLinkRange;
      if (g === t.startY && Q >= t.startX && (g < t.endY || Q <= t.endX) || g > t.startY && g < t.endY || g === t.endY && Q <= t.endX && (g > t.startY || Q >= t.startX)) {
        const e = I + this.metrics.baseline + 2;
        this.ctx.strokeStyle = "#4A90E2", this.ctx.lineWidth = 1, this.ctx.beginPath(), this.ctx.moveTo(C, e), this.ctx.lineTo(C + D, e), this.ctx.stroke();
      }
    }
  }
  /**
   * Render cursor
   */
  renderCursor(A, Q) {
    var C;
    const g = A * this.metrics.width, E = Q * this.metrics.height;
    switch (this.ctx.fillStyle = this.theme.cursor, this.cursorStyle) {
      case "block":
        this.ctx.fillRect(g, E, this.metrics.width, this.metrics.height);
        {
          const o = (C = this.currentBuffer) == null ? void 0 : C.getLine(Q);
          o != null && o[A] && (this.ctx.save(), this.ctx.beginPath(), this.ctx.rect(g, E, this.metrics.width, this.metrics.height), this.ctx.clip(), this.renderCellText(o[A], A, Q, this.theme.cursorAccent), this.ctx.restore());
        }
        break;
      case "underline":
        const I = Math.max(2, Math.floor(this.metrics.height * 0.15));
        this.ctx.fillRect(
          g,
          E + this.metrics.height - I,
          this.metrics.width,
          I
        );
        break;
      case "bar":
        const D = Math.max(2, Math.floor(this.metrics.width * 0.15));
        this.ctx.fillRect(g, E, D, this.metrics.height);
        break;
    }
  }
  // ==========================================================================
  // Cursor Blinking
  // ==========================================================================
  startCursorBlink() {
    this.cursorBlinkInterval = window.setInterval(() => {
      this.cursorVisible = !this.cursorVisible;
    }, 530);
  }
  stopCursorBlink() {
    this.cursorBlinkInterval !== void 0 && (clearInterval(this.cursorBlinkInterval), this.cursorBlinkInterval = void 0), this.cursorVisible = !0;
  }
  // ==========================================================================
  // Public API
  // ==========================================================================
  /**
   * Update theme colors
   */
  setTheme(A) {
    this.theme = { ...b, ...A }, this.palette = [
      this.theme.black,
      this.theme.red,
      this.theme.green,
      this.theme.yellow,
      this.theme.blue,
      this.theme.magenta,
      this.theme.cyan,
      this.theme.white,
      this.theme.brightBlack,
      this.theme.brightRed,
      this.theme.brightGreen,
      this.theme.brightYellow,
      this.theme.brightBlue,
      this.theme.brightMagenta,
      this.theme.brightCyan,
      this.theme.brightWhite
    ];
  }
  /**
   * Update font size
   */
  setFontSize(A) {
    this.fontSize = A, this.metrics = this.measureFont();
  }
  /**
   * Update font family
   */
  setFontFamily(A) {
    this.fontFamily = A, this.metrics = this.measureFont();
  }
  /**
   * Update cursor style
   */
  setCursorStyle(A) {
    this.cursorStyle = A;
  }
  /**
   * Enable/disable cursor blinking
   */
  setCursorBlink(A) {
    A && !this.cursorBlink ? (this.cursorBlink = !0, this.startCursorBlink()) : !A && this.cursorBlink && (this.cursorBlink = !1, this.stopCursorBlink());
  }
  /**
   * Get current font metrics
   */
  /**
   * Render scrollbar (Phase 2)
   * Shows scroll position and allows click/drag interaction
   * @param opacity Opacity level (0-1) for fade in/out effect
   */
  renderScrollbar(A, Q, g, E = 1) {
    const C = this.ctx, I = this.canvas.height / this.devicePixelRatio, D = this.canvas.width / this.devicePixelRatio, o = 8, w = D - o - 4, s = 4, h = I - s * 2;
    if (C.clearRect(w - 2, 0, o + 6, I), C.fillStyle = this.theme.background, C.fillRect(w - 2, 0, o + 6, I), E <= 0 || Q === 0)
      return;
    const N = Q + g, k = Math.max(20, g / N * h), t = A / Q, a = s + (h - k) * (1 - t);
    C.fillStyle = `rgba(128, 128, 128, ${0.1 * E})`, C.fillRect(w, s, o, h);
    const U = A > 0 ? 0.5 : 0.3;
    C.fillStyle = `rgba(128, 128, 128, ${U * E})`, C.fillRect(w, a, o, k);
  }
  getMetrics() {
    return { ...this.metrics };
  }
  /**
   * Get canvas element (needed by SelectionManager)
   */
  getCanvas() {
    return this.canvas;
  }
  /**
   * Set selection manager (for rendering selection)
   */
  setSelectionManager(A) {
    this.selectionManager = A;
  }
  /**
   * Check if a cell at (x, y) is within the current selection.
   * Uses cached selection coordinates for performance.
   */
  isInSelection(A, Q) {
    const g = this.currentSelectionCoords;
    if (!g)
      return !1;
    const { startCol: E, startRow: C, endCol: I, endRow: D } = g;
    return C === D ? Q === C && A >= E && A <= I : Q === C ? A >= E : Q === D ? A <= I : Q > C && Q < D;
  }
  /**
   * Set the currently hovered hyperlink ID for rendering underlines
   */
  setHoveredHyperlinkId(A) {
    this.hoveredHyperlinkId = A;
  }
  /**
   * Set the currently hovered link range for rendering underlines (for regex-detected URLs)
   * Pass null to clear the hover state
   */
  setHoveredLinkRange(A) {
    this.hoveredLinkRange = A;
  }
  /**
   * Get character cell width (for coordinate conversion)
   */
  get charWidth() {
    return this.metrics.width;
  }
  /**
   * Get character cell height (for coordinate conversion)
   */
  get charHeight() {
    return this.metrics.height;
  }
  /**
   * Clear entire canvas
   */
  clear() {
    this.ctx.clearRect(0, 0, this.canvas.width, this.canvas.height), this.ctx.fillStyle = this.theme.background, this.ctx.fillRect(0, 0, this.canvas.width, this.canvas.height);
  }
  /**
   * Cleanup resources
   */
  dispose() {
    this.stopCursorBlink();
  }
}
const l = class n {
  // ms between scroll steps
  constructor(A, Q, g, E) {
    this.selectionStart = null, this.selectionEnd = null, this.isSelecting = !1, this.mouseDownX = 0, this.mouseDownY = 0, this.dragThresholdMet = !1, this.mouseDownTarget = null, this.dirtySelectionRows = /* @__PURE__ */ new Set(), this.selectionChangedEmitter = new J(), this.boundMouseUpHandler = null, this.boundContextMenuHandler = null, this.boundClickHandler = null, this.boundDocumentMouseMoveHandler = null, this.autoScrollInterval = null, this.autoScrollDirection = 0, this.terminal = A, this.renderer = Q, this.wasmTerm = g, this.textarea = E, this.attachEventListeners();
  }
  // pixels from edge to trigger scroll
  /**
   * Get current viewport Y position (how many lines scrolled into history)
   */
  getViewportY() {
    const A = typeof this.terminal.getViewportY == "function" ? this.terminal.getViewportY() : this.terminal.viewportY || 0;
    return Math.max(0, Math.floor(A));
  }
  /**
   * Convert viewport row to absolute buffer row
   * Absolute row is an index into combined buffer: scrollback (0 to len-1) + screen (len to len+rows-1)
   */
  viewportRowToAbsolute(A) {
    const Q = this.wasmTerm.getScrollbackLength(), g = this.getViewportY();
    return Q + A - g;
  }
  /**
   * Convert absolute buffer row to viewport row (may be outside visible range)
   */
  absoluteRowToViewport(A) {
    const Q = this.wasmTerm.getScrollbackLength(), g = this.getViewportY();
    return A - Q + g;
  }
  // ==========================================================================
  // Public API
  // ==========================================================================
  /**
   * Get the selected text as a string
   */
  getSelection() {
    if (!this.selectionStart || !this.selectionEnd)
      return "";
    let { col: A, absoluteRow: Q } = this.selectionStart, { col: g, absoluteRow: E } = this.selectionEnd;
    (Q > E || Q === E && A > g) && ([A, g] = [g, A], [Q, E] = [E, Q]);
    const C = this.wasmTerm.getScrollbackLength();
    let I = "";
    for (let D = Q; D <= E; D++) {
      let o = null;
      if (D < C)
        o = this.wasmTerm.getScrollbackLine(D);
      else {
        const k = D - C;
        o = this.wasmTerm.getLine(k);
      }
      if (!o)
        continue;
      let w = -1;
      const s = D === Q ? A : 0, h = D === E ? g : o.length - 1;
      let N = "";
      for (let k = s; k <= h; k++) {
        const t = o[k];
        if (t && t.codepoint !== 0) {
          let a;
          if (t.grapheme_len > 0)
            if (D < C)
              a = this.wasmTerm.getScrollbackGraphemeString(D, k);
            else {
              const e = D - C;
              a = this.wasmTerm.getGraphemeString(e, k);
            }
          else
            a = String.fromCodePoint(t.codepoint);
          N += a, a.trim() && (w = N.length);
        } else
          N += " ";
      }
      w >= 0 ? N = N.substring(0, w) : N = "", I += N, D < E && (I += `
`);
    }
    return I;
  }
  /**
   * Check if there's an active selection
   */
  hasSelection() {
    return !(!this.selectionStart || !this.selectionEnd || this.isSelecting && !this.dragThresholdMet);
  }
  /**
   * Copy the current selection to clipboard
   * @returns true if there was text to copy, false otherwise
   */
  copySelection() {
    if (!this.hasSelection())
      return !1;
    const A = this.getSelection();
    return A ? (this.copyToClipboard(A), !0) : !1;
  }
  /**
   * Clear the selection
   */
  clearSelection() {
    if (!this.hasSelection())
      return;
    const A = this.normalizeSelection();
    if (A)
      for (let Q = A.startRow; Q <= A.endRow; Q++)
        this.dirtySelectionRows.add(Q);
    this.selectionStart = null, this.selectionEnd = null, this.isSelecting = !1, this.requestRender();
  }
  /**
   * Select all text in the terminal
   */
  selectAll() {
    const A = this.wasmTerm.getDimensions(), Q = this.getViewportY();
    this.selectionStart = { col: 0, absoluteRow: Q }, this.selectionEnd = { col: A.cols - 1, absoluteRow: Q + A.rows - 1 }, this.requestRender(), this.selectionChangedEmitter.fire();
  }
  /**
   * Select text at specific column and row with length
   * xterm.js compatible API
   */
  select(A, Q, g) {
    const E = this.wasmTerm.getDimensions();
    Q = Math.max(0, Math.min(Q, E.rows - 1)), A = Math.max(0, Math.min(A, E.cols - 1));
    let C = Q, I = A + g - 1;
    for (; I >= E.cols; )
      I -= E.cols, C++;
    C = Math.min(C, E.rows - 1);
    const D = this.getViewportY();
    this.selectionStart = { col: A, absoluteRow: D + Q }, this.selectionEnd = { col: I, absoluteRow: D + C }, this.requestRender(), this.selectionChangedEmitter.fire();
  }
  /**
   * Select entire lines from start to end
   * xterm.js compatible API
   */
  selectLines(A, Q) {
    const g = this.wasmTerm.getDimensions();
    A = Math.max(0, Math.min(A, g.rows - 1)), Q = Math.max(0, Math.min(Q, g.rows - 1)), A > Q && ([A, Q] = [Q, A]), this.selectionStart = { col: 0, absoluteRow: this.viewportRowToAbsolute(A) }, this.selectionEnd = { col: g.cols - 1, absoluteRow: this.viewportRowToAbsolute(Q) }, this.requestRender(), this.selectionChangedEmitter.fire();
  }
  /**
   * Get selection position as buffer range
   * xterm.js compatible API
   */
  getSelectionPosition() {
    const A = this.normalizeSelection();
    if (A)
      return {
        start: { x: A.startCol, y: A.startRow },
        end: { x: A.endCol, y: A.endRow }
      };
  }
  /**
   * Deselect all text
   * xterm.js compatible API
   */
  deselect() {
    this.clearSelection(), this.selectionChangedEmitter.fire();
  }
  /**
   * Focus the terminal (make it receive keyboard input)
   */
  focus() {
    const A = this.renderer.getCanvas();
    A.parentElement && A.parentElement.focus();
  }
  /**
   * Get current selection coordinates (for rendering)
   */
  getSelectionCoords() {
    return this.normalizeSelection();
  }
  /**
   * Get dirty selection rows that need redraw (for clearing old highlight)
   */
  getDirtySelectionRows() {
    return this.dirtySelectionRows;
  }
  /**
   * Clear the dirty selection rows tracking (after redraw)
   */
  clearDirtySelectionRows() {
    this.dirtySelectionRows.clear();
  }
  /**
   * Get selection change event accessor
   */
  get onSelectionChange() {
    return this.selectionChangedEmitter.event;
  }
  /**
   * Cleanup resources
   */
  dispose() {
    document.removeEventListener("mousedown", this.documentDown), this.selectionChangedEmitter.dispose(), this.stopAutoScroll(), this.boundMouseUpHandler && (document.removeEventListener("mouseup", this.boundMouseUpHandler), this.boundMouseUpHandler = null), this.boundDocumentMouseMoveHandler && (document.removeEventListener("mousemove", this.boundDocumentMouseMoveHandler), this.boundDocumentMouseMoveHandler = null), this.boundContextMenuHandler && (this.renderer.getCanvas().removeEventListener("contextmenu", this.boundContextMenuHandler), this.boundContextMenuHandler = null), this.boundClickHandler && (document.removeEventListener("click", this.boundClickHandler), this.boundClickHandler = null);
  }
  // ==========================================================================
  // Private Methods
  // ==========================================================================
  /**
   * Attach mouse event listeners to canvas
   */
  attachEventListeners() {
    const A = this.renderer.getCanvas();
    A.addEventListener("mousedown", (Q) => {
      if (Q.button === 0) {
        A.parentElement && A.parentElement.focus();
        const g = this.pixelToCell(Q.offsetX, Q.offsetY);
        this.hasSelection() && this.clearSelection();
        const C = this.viewportRowToAbsolute(g.row);
        this.selectionStart = { col: g.col, absoluteRow: C }, this.selectionEnd = { col: g.col, absoluteRow: C }, this.isSelecting = !0, this.mouseDownX = Q.offsetX, this.mouseDownY = Q.offsetY, this.dragThresholdMet = !1;
      }
    }), A.addEventListener("mousemove", (Q) => {
      if (this.isSelecting) {
        if (!this.dragThresholdMet) {
          const C = Q.offsetX - this.mouseDownX, I = Q.offsetY - this.mouseDownY, D = this.renderer.getMetrics().width * 0.5;
          if (C * C + I * I < D * D)
            return;
          this.dragThresholdMet = !0;
        }
        this.markCurrentSelectionDirty();
        const g = this.pixelToCell(Q.offsetX, Q.offsetY), E = this.viewportRowToAbsolute(g.row);
        this.selectionEnd = { col: g.col, absoluteRow: E }, this.requestRender(), this.updateAutoScroll(Q.offsetY, A.clientHeight);
      }
    }), A.addEventListener("mouseleave", (Q) => {
      if (this.isSelecting) {
        const g = A.getBoundingClientRect();
        Q.clientY < g.top ? this.startAutoScroll(-1) : Q.clientY > g.bottom && this.startAutoScroll(1);
      }
    }), A.addEventListener("mouseenter", () => {
      this.isSelecting && this.stopAutoScroll();
    }), this.boundDocumentMouseMoveHandler = (Q) => {
      if (this.isSelecting) {
        if (!this.dragThresholdMet) {
          const o = Q.clientX - (A.getBoundingClientRect().left + this.mouseDownX), w = Q.clientY - (A.getBoundingClientRect().top + this.mouseDownY), s = this.renderer.getMetrics().width * 0.5;
          if (o * o + w * w < s * s)
            return;
          this.dragThresholdMet = !0;
        }
        const g = A.getBoundingClientRect(), E = Math.max(g.left, Math.min(Q.clientX, g.right)), C = Math.max(g.top, Math.min(Q.clientY, g.bottom)), I = E - g.left, D = C - g.top;
        if ((Q.clientX < g.left || Q.clientX > g.right || Q.clientY < g.top || Q.clientY > g.bottom) && (Q.clientY < g.top ? this.startAutoScroll(-1) : Q.clientY > g.bottom ? this.startAutoScroll(1) : this.stopAutoScroll(), this.autoScrollDirection === 0)) {
          this.markCurrentSelectionDirty();
          const o = this.pixelToCell(I, D), w = this.viewportRowToAbsolute(o.row);
          this.selectionEnd = { col: o.col, absoluteRow: w }, this.requestRender();
        }
      }
    }, document.addEventListener("mousemove", this.boundDocumentMouseMoveHandler), document.addEventListener("mousedown", this.documentDown = (Q) => {
      this.mouseDownTarget = Q.target;
    }), this.boundMouseUpHandler = (Q) => {
      if (this.isSelecting) {
        if (this.isSelecting = !1, this.stopAutoScroll(), !this.dragThresholdMet) {
          this.clearSelection();
          return;
        }
        if (this.hasSelection()) {
          const g = this.getSelection();
          g && (this.copyToClipboard(g), this.selectionChangedEmitter.fire());
        }
      }
    }, document.addEventListener("mouseup", this.boundMouseUpHandler), A.addEventListener("click", (Q) => {
      if (Q.detail === 2) {
        const g = this.pixelToCell(Q.offsetX, Q.offsetY), E = this.getWordAtCell(g.col, g.row);
        if (E) {
          const C = this.viewportRowToAbsolute(g.row);
          this.selectionStart = { col: E.startCol, absoluteRow: C }, this.selectionEnd = { col: E.endCol, absoluteRow: C }, this.requestRender();
          const I = this.getSelection();
          I && (this.copyToClipboard(I), this.selectionChangedEmitter.fire());
        }
      } else if (Q.detail >= 3) {
        const g = this.pixelToCell(Q.offsetX, Q.offsetY), E = this.viewportRowToAbsolute(g.row), C = this.wasmTerm.getScrollbackLength();
        let I = null;
        if (E < C)
          I = this.wasmTerm.getScrollbackLine(E);
        else {
          const o = E - C;
          I = this.wasmTerm.getLine(o);
        }
        let D = -1;
        if (I) {
          for (let o = I.length - 1; o >= 0; o--)
            if (I[o] && I[o].codepoint !== 0 && I[o].codepoint !== 32) {
              D = o;
              break;
            }
        }
        if (D >= 0) {
          this.selectionStart = { col: 0, absoluteRow: E }, this.selectionEnd = { col: D, absoluteRow: E }, this.requestRender();
          const o = this.getSelection();
          o && (this.copyToClipboard(o), this.selectionChangedEmitter.fire());
        }
      }
    }), this.boundContextMenuHandler = (Q) => {
      if (this.renderer.getCanvas().getBoundingClientRect(), this.textarea.style.position = "fixed", this.textarea.style.left = `${Q.clientX}px`, this.textarea.style.top = `${Q.clientY}px`, this.textarea.style.width = "1px", this.textarea.style.height = "1px", this.textarea.style.zIndex = "1000", this.textarea.style.opacity = "0", this.textarea.style.pointerEvents = "auto", this.hasSelection()) {
        const E = this.getSelection();
        this.textarea.value = E, this.textarea.select(), this.textarea.setSelectionRange(0, E.length);
      } else
        this.textarea.value = "";
      this.textarea.focus(), setTimeout(() => {
        const E = () => {
          this.textarea.style.pointerEvents = "none", this.textarea.style.zIndex = "-10", this.textarea.style.width = "0", this.textarea.style.height = "0", this.textarea.style.left = "0", this.textarea.style.top = "0", this.textarea.value = "", document.removeEventListener("click", E), document.removeEventListener("contextmenu", E), this.textarea.removeEventListener("blur", E);
        };
        document.addEventListener("click", E, { once: !0 }), document.addEventListener("contextmenu", E, { once: !0 }), this.textarea.addEventListener("blur", E, { once: !0 });
      }, 10);
    }, A.addEventListener("contextmenu", this.boundContextMenuHandler), this.boundClickHandler = (Q) => {
      if (this.isSelecting || this.mouseDownTarget && A.contains(this.mouseDownTarget))
        return;
      const E = Q.target;
      A.contains(E) || this.hasSelection() && this.clearSelection();
    }, document.addEventListener("click", this.boundClickHandler);
  }
  /**
   * Mark current selection rows as dirty for redraw
   */
  markCurrentSelectionDirty() {
    const A = this.normalizeSelection();
    if (A)
      for (let Q = A.startRow; Q <= A.endRow; Q++)
        this.dirtySelectionRows.add(Q);
  }
  /**
   * Update auto-scroll based on mouse Y position within canvas
   */
  updateAutoScroll(A, Q) {
    const g = n.AUTO_SCROLL_EDGE_SIZE;
    A < g ? this.startAutoScroll(-1) : A > Q - g ? this.startAutoScroll(1) : this.stopAutoScroll();
  }
  /**
   * Start auto-scrolling in the given direction
   */
  startAutoScroll(A) {
    this.autoScrollInterval !== null && this.autoScrollDirection === A || (this.stopAutoScroll(), this.autoScrollDirection = A, this.autoScrollInterval = setInterval(() => {
      if (!this.isSelecting) {
        this.stopAutoScroll();
        return;
      }
      const Q = n.AUTO_SCROLL_SPEED * this.autoScrollDirection;
      if (this.terminal.scrollLines(Q), this.selectionEnd) {
        const g = this.wasmTerm.getDimensions();
        if (this.autoScrollDirection < 0) {
          const E = this.viewportRowToAbsolute(0);
          E < this.selectionEnd.absoluteRow && (this.selectionEnd = { col: 0, absoluteRow: E });
        } else {
          const E = this.viewportRowToAbsolute(g.rows - 1);
          E > this.selectionEnd.absoluteRow && (this.selectionEnd = { col: g.cols - 1, absoluteRow: E });
        }
      }
      this.requestRender();
    }, n.AUTO_SCROLL_INTERVAL));
  }
  /**
   * Stop auto-scrolling
   */
  stopAutoScroll() {
    this.autoScrollInterval !== null && (clearInterval(this.autoScrollInterval), this.autoScrollInterval = null), this.autoScrollDirection = 0;
  }
  /**
   * Convert pixel coordinates to terminal cell coordinates
   */
  pixelToCell(A, Q) {
    const g = this.renderer.getMetrics(), E = Math.floor(A / g.width), C = Math.floor(Q / g.height);
    return {
      col: Math.max(0, Math.min(E, this.terminal.cols - 1)),
      row: Math.max(0, Math.min(C, this.terminal.rows - 1))
    };
  }
  /**
   * Normalize selection coordinates (handle backward selection)
   * Returns coordinates in VIEWPORT space for rendering, clamped to visible area
   */
  normalizeSelection() {
    if (!this.selectionStart || !this.selectionEnd)
      return null;
    let { col: A, absoluteRow: Q } = this.selectionStart, { col: g, absoluteRow: E } = this.selectionEnd;
    (Q > E || Q === E && A > g) && ([A, g] = [g, A], [Q, E] = [E, Q]);
    let C = this.absoluteRowToViewport(Q), I = this.absoluteRowToViewport(E);
    const D = this.wasmTerm.getDimensions(), o = D.rows - 1;
    return I < 0 || C > o ? null : (C < 0 && (C = 0, A = 0), I > o && (I = o, g = D.cols - 1), { startCol: A, startRow: C, endCol: g, endRow: I });
  }
  /**
   * Get word boundaries at a cell position
   */
  getWordAtCell(A, Q) {
    const g = this.viewportRowToAbsolute(Q), E = this.wasmTerm.getScrollbackLength();
    let C;
    if (g < E)
      C = this.wasmTerm.getScrollbackLine(g);
    else {
      const w = g - E;
      C = this.wasmTerm.getLine(w);
    }
    if (!C)
      return null;
    const I = (w) => {
      if (!w || w.codepoint === 0)
        return !1;
      const s = String.fromCodePoint(w.codepoint);
      return /[\w\-./~@+]/.test(s);
    };
    if (!I(C[A]))
      return null;
    let D = A;
    for (; D > 0 && I(C[D - 1]); )
      D--;
    let o = A;
    for (; o < C.length - 1 && I(C[o + 1]); )
      o++;
    return { startCol: D, endCol: o };
  }
  /**
   * Copy text to clipboard
   *
   * Strategy (modern APIs first):
   * 1. Try ClipboardItem API (works in Safari and modern browsers)
   *    - Safari requires the ClipboardItem to be created synchronously within user gesture
   * 2. Try navigator.clipboard.writeText (modern async API, may fail in Safari)
   * 3. Fall back to execCommand (legacy, for older browsers)
   */
  copyToClipboard(A) {
    if (navigator.clipboard && typeof ClipboardItem < "u")
      try {
        const Q = new Blob([A], { type: "text/plain" }), g = new ClipboardItem({
          "text/plain": Q
        });
        navigator.clipboard.write([g]).catch((E) => {
          console.warn("ClipboardItem write failed, trying writeText:", E), this.copyWithWriteText(A);
        });
        return;
      } catch {
      }
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(A).catch((Q) => {
        console.warn("Clipboard writeText failed, trying execCommand:", Q), this.copyWithExecCommand(A);
      });
      return;
    }
    this.copyWithExecCommand(A);
  }
  /**
   * Copy using navigator.clipboard.writeText
   */
  copyWithWriteText(A) {
    navigator.clipboard && navigator.clipboard.writeText ? navigator.clipboard.writeText(A).catch((Q) => {
      console.warn("Clipboard writeText failed, trying execCommand:", Q), this.copyWithExecCommand(A);
    }) : this.copyWithExecCommand(A);
  }
  /**
   * Copy using legacy execCommand (fallback for older browsers)
   */
  copyWithExecCommand(A) {
    const Q = document.activeElement;
    try {
      const g = this.textarea;
      g.value = A, g.style.position = "fixed", g.style.left = "-9999px", g.style.top = "0", g.style.width = "1px", g.style.height = "1px", g.style.opacity = "0", g.focus(), g.select(), g.setSelectionRange(0, A.length);
      const E = document.execCommand("copy");
      Q && Q.focus(), E || console.warn("execCommand copy failed");
    } catch (g) {
      console.warn("execCommand copy threw:", g), Q && Q.focus();
    }
  }
  /**
   * Request a render update (triggers selection overlay redraw)
   */
  requestRender() {
  }
};
l.AUTO_SCROLL_EDGE_SIZE = 30;
l.AUTO_SCROLL_SPEED = 3;
l.AUTO_SCROLL_INTERVAL = 50;
let gA = l;
class iA {
  // 200ms fade animation
  constructor(A = {}) {
    this.unicode = {
      get activeVersion() {
        return "15.1";
      }
    }, this.dataEmitter = new J(), this.resizeEmitter = new J(), this.bellEmitter = new J(), this.selectionChangeEmitter = new J(), this.keyEmitter = new J(), this.titleChangeEmitter = new J(), this.scrollEmitter = new J(), this.renderEmitter = new J(), this.cursorMoveEmitter = new J(), this.onData = this.dataEmitter.event, this.onResize = this.resizeEmitter.event, this.onBell = this.bellEmitter.event, this.onSelectionChange = this.selectionChangeEmitter.event, this.onKey = this.keyEmitter.event, this.onTitleChange = this.titleChangeEmitter.event, this.onScroll = this.scrollEmitter.event, this.onRender = this.renderEmitter.event, this.onCursorMove = this.cursorMoveEmitter.event, this.isOpen = !1, this.isDisposed = !1, this.writeQueue = [], this.awaitingEcho = !1, this.addons = [], this.currentTitle = "", this.viewportY = 0, this.targetViewportY = 0, this.lastCursorY = 0, this.isDraggingScrollbar = !1, this.scrollbarDragStart = null, this.scrollbarDragStartViewportY = 0, this.scrollbarVisible = !1, this.scrollbarOpacity = 0, this.SCROLLBAR_HIDE_DELAY_MS = 1500, this.SCROLLBAR_FADE_DURATION_MS = 200, this.animateScroll = () => {
      if (!this.wasmTerm || this.scrollAnimationStartTime === void 0)
        return;
      const g = this.options.smoothScrollDuration ?? 100, E = this.targetViewportY - this.viewportY;
      if (Math.abs(E) < 0.01) {
        this.viewportY = this.targetViewportY, this.scrollEmitter.fire(Math.floor(this.viewportY)), this.getScrollbackLength() > 0 && this.showScrollbar(), this.scrollAnimationFrame = void 0, this.scrollAnimationStartTime = void 0, this.scrollAnimationStartY = void 0;
        return;
      }
      const D = 1 - (1 / (g / 1e3 * 60)) ** 2;
      this.viewportY += E * D;
      const o = Math.floor(this.viewportY);
      this.scrollEmitter.fire(o), this.getScrollbackLength() > 0 && this.showScrollbar(), this.scrollAnimationFrame = requestAnimationFrame(this.animateScroll);
    }, this.handleMouseMove = (g) => {
      if (!(!this.canvas || !this.renderer || !this.wasmTerm)) {
        if (this.isDraggingScrollbar) {
          this.processScrollbarDrag(g);
          return;
        }
        if (this.linkDetector) {
          if (this.mouseMoveThrottleTimeout) {
            this.pendingMouseMove = g;
            return;
          }
          this.processMouseMove(g), this.mouseMoveThrottleTimeout = window.setTimeout(() => {
            if (this.mouseMoveThrottleTimeout = void 0, this.pendingMouseMove) {
              const E = this.pendingMouseMove;
              this.pendingMouseMove = void 0, this.processMouseMove(E);
            }
          }, 16);
        }
      }
    }, this.handleMouseLeave = () => {
      var g, E;
      this.renderer && this.wasmTerm && ((this.renderer.hoveredHyperlinkId || 0) > 0 && this.renderer.setHoveredHyperlinkId(0), this.renderer.setHoveredLinkRange(null)), this.currentHoveredLink && ((E = (g = this.currentHoveredLink).hover) == null || E.call(g, !1), this.currentHoveredLink = void 0, this.element && (this.element.style.cursor = "text", this.canvas && (this.canvas.style.cursor = "text")));
    }, this.handleClick = async (g) => {
      if (!this.canvas || !this.renderer || !this.linkDetector || !this.wasmTerm)
        return;
      const E = this.canvas.getBoundingClientRect(), C = Math.floor((g.clientX - E.left) / this.renderer.charWidth), D = Math.floor((g.clientY - E.top) / this.renderer.charHeight), o = this.wasmTerm.getScrollbackLength();
      let w;
      const s = this.getViewportY(), h = Math.max(0, Math.floor(s));
      if (h > 0)
        if (D < h)
          w = o - h + D;
        else {
          const k = D - h;
          w = o + k;
        }
      else
        w = o + D;
      const N = await this.linkDetector.getLinkAt(C, w);
      N && (N.activate(g), (g.ctrlKey || g.metaKey) && g.preventDefault());
    }, this.handleWheel = (g) => {
      var C, I, D;
      if (g.preventDefault(), g.stopPropagation(), this.customWheelEventHandler && this.customWheelEventHandler(g))
        return;
      if (((C = this.wasmTerm) == null ? void 0 : C.isAlternateScreen()) ?? !1) {
        const o = g.deltaY > 0 ? "down" : "up", w = Math.min(Math.abs(Math.round(g.deltaY / 33)), 5);
        for (let s = 0; s < w; s++)
          o === "up" ? this.dataEmitter.fire("\x1B[A") : this.dataEmitter.fire("\x1B[B");
      } else {
        let o;
        if (g.deltaMode === WheelEvent.DOM_DELTA_PIXEL) {
          const w = ((D = (I = this.renderer) == null ? void 0 : I.getMetrics()) == null ? void 0 : D.height) ?? 20;
          o = g.deltaY / w;
        } else
          g.deltaMode === WheelEvent.DOM_DELTA_LINE ? o = g.deltaY : g.deltaMode === WheelEvent.DOM_DELTA_PAGE ? o = g.deltaY * this.rows : o = g.deltaY / 33;
        if (o !== 0) {
          const w = this.viewportY - o;
          this.smoothScrollTo(w);
        }
      }
    }, this.handleMouseDown = (g) => {
      if (!this.canvas || !this.renderer || !this.wasmTerm)
        return;
      const E = this.wasmTerm.getScrollbackLength();
      if (E === 0)
        return;
      const C = this.canvas.getBoundingClientRect(), I = g.clientX - C.left, D = g.clientY - C.top, o = C.width, w = C.height, s = 8, h = o - s - 4, N = 4;
      if (I >= h && I <= h + s) {
        g.preventDefault(), g.stopPropagation(), g.stopImmediatePropagation();
        const k = w - N * 2, t = this.rows, a = E + t, e = Math.max(20, t / a * k), U = this.viewportY / E, M = N + (k - e) * (1 - U);
        if (D >= M && D <= M + e)
          this.isDraggingScrollbar = !0, this.scrollbarDragStart = D, this.scrollbarDragStartViewportY = this.viewportY, this.canvas && (this.canvas.style.userSelect = "none", this.canvas.style.webkitUserSelect = "none");
        else {
          const F = 1 - (D - N) / k, L = Math.round(F * E);
          this.scrollToLine(Math.max(0, Math.min(E, L)));
        }
      }
    }, this.handleMouseUp = () => {
      this.isDraggingScrollbar && (this.isDraggingScrollbar = !1, this.scrollbarDragStart = null, this.canvas && (this.canvas.style.userSelect = "", this.canvas.style.webkitUserSelect = ""), this.scrollbarVisible && this.getScrollbackLength() > 0 && this.showScrollbar());
    }, this.ghostty = A.ghostty ?? oA();
    const Q = {
      cols: A.cols ?? 80,
      rows: A.rows ?? 24,
      cursorBlink: A.cursorBlink ?? !1,
      cursorStyle: A.cursorStyle ?? "block",
      theme: A.theme ?? {},
      scrollback: A.scrollback ?? 1e4,
      fontSize: A.fontSize ?? 15,
      fontFamily: A.fontFamily ?? "monospace",
      allowTransparency: A.allowTransparency ?? !1,
      convertEol: A.convertEol ?? !1,
      disableStdin: A.disableStdin ?? !1,
      smoothScrollDuration: A.smoothScrollDuration ?? 100
      // Default: 100ms smooth scroll
    };
    this.options = new Proxy(Q, {
      set: (g, E, C) => {
        const I = g[E];
        return g[E] = C, this.isOpen && this.handleOptionChange(E, C, I), !0;
      }
    }), this.cols = this.options.cols, this.rows = this.options.rows, this.buffer = new v(this);
  }
  // ==========================================================================
  // Option Change Handling (for mutable options)
  // ==========================================================================
  /**
   * Handle runtime option changes (called when options are modified after terminal is open)
   * This enables xterm.js compatibility where options can be changed at runtime
   */
  handleOptionChange(A, Q, g) {
    if (Q !== g)
      switch (A) {
        case "disableStdin":
          break;
        case "cursorBlink":
        case "cursorStyle":
          this.renderer && (this.renderer.setCursorStyle(this.options.cursorStyle), this.renderer.setCursorBlink(this.options.cursorBlink));
          break;
        case "theme":
          this.renderer && console.warn("ghostty-web: theme changes after open() are not yet fully supported");
          break;
        case "fontSize":
          this.renderer && (this.renderer.setFontSize(this.options.fontSize), this.handleFontChange());
          break;
        case "fontFamily":
          this.renderer && (this.renderer.setFontFamily(this.options.fontFamily), this.handleFontChange());
          break;
        case "cols":
        case "rows":
          this.resize(this.options.cols, this.options.rows);
          break;
      }
  }
  /**
   * Handle font changes (fontSize or fontFamily)
   * Updates canvas size to match new font metrics and forces a full re-render
   */
  handleFontChange() {
    if (!this.renderer || !this.wasmTerm || !this.canvas)
      return;
    this.selectionManager && this.selectionManager.clearSelection(), this.renderer.resize(this.cols, this.rows);
    const A = this.renderer.getMetrics();
    this.canvas.width = A.width * this.cols, this.canvas.height = A.height * this.rows, this.canvas.style.width = `${A.width * this.cols}px`, this.canvas.style.height = `${A.height * this.rows}px`, this.renderer.render(this.wasmTerm, !0, this.viewportY, this);
  }
  /**
   * Parse a CSS color string to 0xRRGGBB format.
   * Returns 0 if the color is undefined or invalid.
   */
  parseColorToHex(A) {
    if (!A)
      return 0;
    if (A.startsWith("#")) {
      let g = A.slice(1);
      g.length === 3 && (g = g[0] + g[0] + g[1] + g[1] + g[2] + g[2]);
      const E = Number.parseInt(g, 16);
      return Number.isNaN(E) ? 0 : E;
    }
    const Q = A.match(/rgb\((\d+),\s*(\d+),\s*(\d+)\)/);
    if (Q) {
      const g = Number.parseInt(Q[1], 10), E = Number.parseInt(Q[2], 10), C = Number.parseInt(Q[3], 10);
      return g << 16 | E << 8 | C;
    }
    return 0;
  }
  /**
   * Convert terminal options to WASM terminal config.
   */
  buildWasmConfig() {
    const A = this.options.theme, Q = this.options.scrollback;
    if (!A && Q === 1e4)
      return;
    const g = [
      this.parseColorToHex(A == null ? void 0 : A.black),
      this.parseColorToHex(A == null ? void 0 : A.red),
      this.parseColorToHex(A == null ? void 0 : A.green),
      this.parseColorToHex(A == null ? void 0 : A.yellow),
      this.parseColorToHex(A == null ? void 0 : A.blue),
      this.parseColorToHex(A == null ? void 0 : A.magenta),
      this.parseColorToHex(A == null ? void 0 : A.cyan),
      this.parseColorToHex(A == null ? void 0 : A.white),
      this.parseColorToHex(A == null ? void 0 : A.brightBlack),
      this.parseColorToHex(A == null ? void 0 : A.brightRed),
      this.parseColorToHex(A == null ? void 0 : A.brightGreen),
      this.parseColorToHex(A == null ? void 0 : A.brightYellow),
      this.parseColorToHex(A == null ? void 0 : A.brightBlue),
      this.parseColorToHex(A == null ? void 0 : A.brightMagenta),
      this.parseColorToHex(A == null ? void 0 : A.brightCyan),
      this.parseColorToHex(A == null ? void 0 : A.brightWhite)
    ];
    return {
      scrollbackLimit: Q,
      fgColor: this.parseColorToHex(A == null ? void 0 : A.foreground),
      bgColor: this.parseColorToHex(A == null ? void 0 : A.background),
      cursorColor: this.parseColorToHex(A == null ? void 0 : A.cursor),
      palette: g
    };
  }
  // ==========================================================================
  // Lifecycle Methods
  // ==========================================================================
  /**
   * Open terminal in a parent element
   *
   * Initializes all components and starts rendering.
   * Requires a pre-loaded Ghostty instance passed to the constructor.
   */
  open(A) {
    if (this.isOpen)
      throw new Error("Terminal is already open");
    if (this.isDisposed)
      throw new Error("Terminal has been disposed");
    this.element = A, this.isOpen = !0;
    try {
      A.hasAttribute("tabindex") || A.setAttribute("tabindex", "0"), A.setAttribute("contenteditable", "true"), A.addEventListener("beforeinput", (o) => {
        o.target === A && o.preventDefault();
      }), A.setAttribute("role", "textbox"), A.setAttribute("aria-label", "Terminal input"), A.setAttribute("aria-multiline", "true");
      const Q = this.buildWasmConfig();
      this.wasmTerm = this.ghostty.createTerminal(this.cols, this.rows, Q), this.canvas = document.createElement("canvas"), this.canvas.style.display = "block", this.canvas.style.cursor = "text", A.appendChild(this.canvas), this.textarea = document.createElement("textarea"), this.textarea.setAttribute("autocorrect", "off"), this.textarea.setAttribute("autocapitalize", "off"), this.textarea.setAttribute("spellcheck", "false"), this.textarea.setAttribute("tabindex", "0"), this.textarea.setAttribute("aria-label", "Terminal input"), this.textarea.style.position = "absolute", this.textarea.style.left = "0", this.textarea.style.top = "0", this.textarea.style.width = "1px", this.textarea.style.height = "1px", this.textarea.style.padding = "0", this.textarea.style.border = "none", this.textarea.style.margin = "0", this.textarea.style.opacity = "0", this.textarea.style.clipPath = "inset(50%)", this.textarea.style.overflow = "hidden", this.textarea.style.whiteSpace = "nowrap", this.textarea.style.resize = "none", A.appendChild(this.textarea);
      const g = this.textarea;
      this.canvas.addEventListener("mousedown", (o) => {
        o.preventDefault(), g.focus();
      }), this.canvas.addEventListener("touchend", (o) => {
        o.preventDefault(), g.focus();
      }), this.renderer = new BA(this.canvas, {
        fontSize: this.options.fontSize,
        fontFamily: this.options.fontFamily,
        cursorStyle: this.options.cursorStyle,
        cursorBlink: this.options.cursorBlink,
        theme: this.options.theme
      }), this.renderer.resize(this.cols, this.rows);
      const E = this.canvas, C = this.renderer, I = this.wasmTerm, D = {
        hasMouseTracking: () => (I == null ? void 0 : I.hasMouseTracking()) ?? !1,
        hasSgrMouseMode: () => (I == null ? void 0 : I.getMode(1006, !1)) ?? !0,
        // SGR extended mode
        getCellDimensions: () => ({
          width: C.charWidth,
          height: C.charHeight
        }),
        getCanvasOffset: () => {
          const o = E.getBoundingClientRect();
          return { left: o.left, top: o.top };
        }
      };
      this.inputHandler = new _(
        this.ghostty,
        A,
        (o) => {
          var w;
          this.options.disableStdin || ((w = this.selectionManager) == null || w.clearSelection(), this.awaitingEcho = !0, this.dataEmitter.fire(o));
        },
        () => {
          this.bellEmitter.fire();
        },
        (o) => {
          this.keyEmitter.fire(o);
        },
        this.customKeyEventHandler,
        (o) => {
          var w;
          return ((w = this.wasmTerm) == null ? void 0 : w.getMode(o, !1)) ?? !1;
        },
        () => this.copySelection(),
        this.textarea,
        D
      ), this.selectionManager = new gA(
        this,
        this.renderer,
        this.wasmTerm,
        this.textarea
      ), this.renderer.setSelectionManager(this.selectionManager), this.selectionManager.onSelectionChange(() => {
        this.selectionChangeEmitter.fire();
      }), this.linkDetector = new $(this), this.linkDetector.registerProvider(new AA(this)), this.linkDetector.registerProvider(new QA(this)), A.addEventListener("mousedown", this.handleMouseDown, { capture: !0 }), A.addEventListener("mousemove", this.handleMouseMove), A.addEventListener("mouseleave", this.handleMouseLeave), A.addEventListener("click", this.handleClick), document.addEventListener("mouseup", this.handleMouseUp), A.addEventListener("wheel", this.handleWheel, { passive: !1, capture: !0 }), this.renderer.render(this.wasmTerm, !0, this.viewportY, this, this.scrollbarOpacity), this.startRenderLoop(), this.focus();
    } catch (Q) {
      throw this.isOpen = !1, this.cleanupComponents(), new Error(`Failed to open terminal: ${Q}`);
    }
  }
  /**
   * Write data to terminal
   */
  write(A, Q) {
    this.assertOpen(), this.options.convertEol && typeof A == "string" && (A = A.replace(/\n/g, `\r
`)), this.writeInternal(A, Q);
  }
  /**
   * Internal write implementation (extracted from write())
   */
  writeInternal(A, Q) {
    var g;
    this.wasmTerm.write(A), this.processTerminalResponses(), typeof A == "string" && A.includes("\x07") ? this.bellEmitter.fire() : A instanceof Uint8Array && A.includes(7) && this.bellEmitter.fire(), (g = this.linkDetector) == null || g.invalidateCache(), this.viewportY !== 0 && this.scrollToBottom(), typeof A == "string" && A.includes("\x1B]") && this.checkForTitleChange(A), Q && requestAnimationFrame(Q), this.awaitingEcho && (this.awaitingEcho = !1, this.renderer && this.wasmTerm && this.renderer.render(this.wasmTerm, !1, this.viewportY, this, this.scrollbarOpacity));
  }
  /**
   * Write data with newline
   */
  writeln(A, Q) {
    if (typeof A == "string")
      this.write(A + `\r
`, Q);
    else {
      const g = new Uint8Array(A.length + 2);
      g.set(A), g[A.length] = 13, g[A.length + 1] = 10, this.write(g, Q);
    }
  }
  /**
   * Paste text into terminal (triggers bracketed paste if supported)
   */
  paste(A) {
    this.assertOpen(), !this.options.disableStdin && (this.awaitingEcho = !0, this.wasmTerm.hasBracketedPaste() ? this.dataEmitter.fire("\x1B[200~" + A + "\x1B[201~") : this.dataEmitter.fire(A));
  }
  /**
   * Input data into terminal (as if typed by user)
   *
   * @param data - Data to input
   * @param wasUserInput - If true, triggers onData event (default: false for compat with some apps)
   */
  input(A, Q = !1) {
    this.assertOpen(), !this.options.disableStdin && (Q ? (this.awaitingEcho = !0, this.dataEmitter.fire(A)) : this.write(A));
  }
  /**
   * Resize terminal
   */
  resize(A, Q) {
    if (this.assertOpen(), !(A === this.cols && Q === this.rows)) {
      this.cancelRenderLoop();
      try {
        this.cols = A, this.rows = Q, this.wasmTerm.resize(A, Q), this.renderer.resize(A, Q);
        const g = this.renderer.getMetrics();
        this.canvas.width = g.width * A, this.canvas.height = g.height * Q, this.canvas.style.width = `${g.width * A}px`, this.canvas.style.height = `${g.height * Q}px`, this.resizeEmitter.fire({ cols: A, rows: Q }), this.renderer.render(this.wasmTerm, !0, this.viewportY, this);
      } catch (g) {
        console.error("Terminal resize failed:", g);
      }
      this.flushWriteQueue(), this.startRenderLoop();
    }
  }
  /**
   * Clear terminal screen
   */
  clear() {
    this.assertOpen(), this.wasmTerm.write("\x1B[2J\x1B[H");
  }
  /**
   * Reset terminal state
   */
  reset() {
    this.assertOpen(), this.wasmTerm && this.wasmTerm.free();
    const A = this.buildWasmConfig();
    this.wasmTerm = this.ghostty.createTerminal(this.cols, this.rows, A), this.renderer.clear(), this.currentTitle = "";
  }
  /**
   * Focus terminal input
   */
  focus() {
    this.isOpen && this.element && (this.element.focus(), setTimeout(() => {
      var A;
      (A = this.element) == null || A.focus();
    }, 0));
  }
  /**
   * Blur terminal (remove focus)
   */
  blur() {
    this.isOpen && this.element && this.element.blur();
  }
  /**
   * Load an addon
   */
  loadAddon(A) {
    A.activate(this), this.addons.push(A);
  }
  // ==========================================================================
  // Selection API (xterm.js compatible)
  // ==========================================================================
  /**
   * Get the selected text as a string
   */
  getSelection() {
    var A;
    return ((A = this.selectionManager) == null ? void 0 : A.getSelection()) || "";
  }
  /**
   * Check if there's an active selection
   */
  hasSelection() {
    var A;
    return ((A = this.selectionManager) == null ? void 0 : A.hasSelection()) || !1;
  }
  /**
   * Clear the current selection
   */
  clearSelection() {
    var A;
    (A = this.selectionManager) == null || A.clearSelection();
  }
  /**
   * Copy the current selection to clipboard
   * @returns true if there was text to copy, false otherwise
   */
  copySelection() {
    var A;
    return ((A = this.selectionManager) == null ? void 0 : A.copySelection()) || !1;
  }
  /**
   * Select all text in the terminal
   */
  selectAll() {
    var A;
    (A = this.selectionManager) == null || A.selectAll();
  }
  /**
   * Select text at specific column and row with length
   */
  select(A, Q, g) {
    var E;
    (E = this.selectionManager) == null || E.select(A, Q, g);
  }
  /**
   * Select entire lines from start to end
   */
  selectLines(A, Q) {
    var g;
    (g = this.selectionManager) == null || g.selectLines(A, Q);
  }
  /**
   * Get selection position as buffer range
   */
  /**
   * Get the current viewport Y position.
   *
   * This is the number of lines scrolled back from the bottom of the
   * scrollback buffer. It may be fractional during smooth scrolling.
   */
  getViewportY() {
    return this.viewportY;
  }
  getSelectionPosition() {
    var A;
    return (A = this.selectionManager) == null ? void 0 : A.getSelectionPosition();
  }
  // ==========================================================================
  // Phase 1: Custom Event Handlers
  // ==========================================================================
  /**
   * Attach a custom keyboard event handler
   * Returns true to prevent default handling
   */
  attachCustomKeyEventHandler(A) {
    this.customKeyEventHandler = A, this.inputHandler && this.inputHandler.setCustomKeyEventHandler(A);
  }
  /**
   * Attach a custom wheel event handler (Phase 2)
   * Returns true to prevent default handling
   */
  attachCustomWheelEventHandler(A) {
    this.customWheelEventHandler = A;
  }
  // ==========================================================================
  // Link Detection Methods
  // ==========================================================================
  /**
   * Register a custom link provider
   * Multiple providers can be registered to detect different types of links
   *
   * @example
   * ```typescript
   * term.registerLinkProvider({
   *   provideLinks(y, callback) {
   *     // Detect URLs, file paths, etc.
   *     callback(detectedLinks);
   *   }
   * });
   * ```
   */
  registerLinkProvider(A) {
    if (!this.linkDetector)
      throw new Error("Terminal must be opened before registering link providers");
    this.linkDetector.registerProvider(A);
  }
  // ==========================================================================
  // Phase 2: Scrolling Methods
  // ==========================================================================
  /**
   * Scroll viewport by a number of lines
   * @param amount Number of lines to scroll (positive = down, negative = up)
   */
  scrollLines(A) {
    if (!this.wasmTerm)
      throw new Error("Terminal not open");
    const Q = this.getScrollbackLength(), E = Math.max(0, Math.min(Q, this.viewportY - A));
    E !== this.viewportY && (this.viewportY = E, this.scrollEmitter.fire(this.viewportY), Q > 0 && this.showScrollbar());
  }
  /**
   * Scroll viewport by a number of pages
   * @param amount Number of pages to scroll (positive = down, negative = up)
   */
  scrollPages(A) {
    this.scrollLines(A * this.rows);
  }
  /**
   * Scroll viewport to the top of the scrollback buffer
   */
  scrollToTop() {
    const A = this.getScrollbackLength();
    A > 0 && this.viewportY !== A && (this.viewportY = A, this.scrollEmitter.fire(this.viewportY), this.showScrollbar());
  }
  /**
   * Scroll viewport to the bottom (current output)
   */
  scrollToBottom() {
    this.viewportY !== 0 && (this.viewportY = 0, this.scrollEmitter.fire(this.viewportY), this.getScrollbackLength() > 0 && this.showScrollbar());
  }
  /**
   * Scroll viewport to a specific line in the buffer
   * @param line Line number (0 = top of scrollback, scrollbackLength = bottom)
   */
  scrollToLine(A) {
    const Q = this.getScrollbackLength(), g = Math.max(0, Math.min(Q, A));
    g !== this.viewportY && (this.viewportY = g, this.scrollEmitter.fire(this.viewportY), Q > 0 && this.showScrollbar());
  }
  /**
   * Smoothly scroll to a target viewport position
   * @param targetY Target viewport Y position (in lines, can be fractional)
   */
  smoothScrollTo(A) {
    if (!this.wasmTerm)
      return;
    const Q = this.getScrollbackLength(), E = Math.max(0, Math.min(Q, A));
    if ((this.options.smoothScrollDuration ?? 100) === 0) {
      this.viewportY = E, this.targetViewportY = E, this.scrollEmitter.fire(Math.floor(this.viewportY)), Q > 0 && this.showScrollbar();
      return;
    }
    this.targetViewportY = E, !this.scrollAnimationFrame && (this.scrollAnimationStartTime = Date.now(), this.scrollAnimationStartY = this.viewportY, this.animateScroll());
  }
  // ==========================================================================
  // Lifecycle
  // ==========================================================================
  /**
   * Dispose terminal and clean up resources
   */
  dispose() {
    if (!this.isDisposed) {
      this.isDisposed = !0, this.isOpen = !1, this.cancelRenderLoop(), this.writeQueue.length = 0, this.scrollAnimationFrame && (cancelAnimationFrame(this.scrollAnimationFrame), this.scrollAnimationFrame = void 0), this.mouseMoveThrottleTimeout && (clearTimeout(this.mouseMoveThrottleTimeout), this.mouseMoveThrottleTimeout = void 0), this.pendingMouseMove = void 0;
      for (const A of this.addons)
        A.dispose();
      this.addons = [], this.cleanupComponents(), this.dataEmitter.dispose(), this.resizeEmitter.dispose(), this.bellEmitter.dispose(), this.selectionChangeEmitter.dispose(), this.keyEmitter.dispose(), this.titleChangeEmitter.dispose(), this.scrollEmitter.dispose(), this.renderEmitter.dispose(), this.cursorMoveEmitter.dispose();
    }
  }
  // ==========================================================================
  // Private Methods
  // ==========================================================================
  /**
   * Cancel the render loop
   */
  cancelRenderLoop() {
    this.animationFrameId && (cancelAnimationFrame(this.animationFrameId), this.animationFrameId = void 0);
  }
  /**
   * Flush any writes that were queued during resize
   */
  flushWriteQueue() {
    for (; this.writeQueue.length > 0; ) {
      const A = this.writeQueue.shift();
      this.wasmTerm.write(A);
    }
  }
  /**
   * Start the render loop
   */
  startRenderLoop() {
    if (this.animationFrameId)
      return;
    const A = () => {
      if (!this.isDisposed && this.isOpen) {
        this.renderer.render(this.wasmTerm, !1, this.viewportY, this, this.scrollbarOpacity);
        const Q = this.wasmTerm.getCursor();
        Q.y !== this.lastCursorY && (this.lastCursorY = Q.y, this.cursorMoveEmitter.fire()), this.animationFrameId = requestAnimationFrame(A);
      }
    };
    A();
  }
  /**
   * Get a line from native WASM scrollback buffer
   * Implements IScrollbackProvider
   */
  getScrollbackLine(A) {
    return this.wasmTerm ? this.wasmTerm.getScrollbackLine(A) : null;
  }
  /**
   * Get scrollback length from native WASM
   * Implements IScrollbackProvider
   */
  getScrollbackLength() {
    return this.wasmTerm ? this.wasmTerm.getScrollbackLength() : 0;
  }
  /**
   * Clean up components (called on dispose or error)
   */
  cleanupComponents() {
    this.selectionManager && (this.selectionManager.dispose(), this.selectionManager = void 0), this.inputHandler && (this.inputHandler.dispose(), this.inputHandler = void 0), this.renderer && (this.renderer.dispose(), this.renderer = void 0), this.canvas && this.canvas.parentNode && (this.canvas.parentNode.removeChild(this.canvas), this.canvas = void 0), this.textarea && this.textarea.parentNode && (this.textarea.parentNode.removeChild(this.textarea), this.textarea = void 0), this.element && (this.element.removeEventListener("wheel", this.handleWheel), this.element.removeEventListener("mousedown", this.handleMouseDown, { capture: !0 }), this.element.removeEventListener("mousemove", this.handleMouseMove), this.element.removeEventListener("mouseleave", this.handleMouseLeave), this.element.removeEventListener("click", this.handleClick), this.element.removeAttribute("contenteditable"), this.element.removeAttribute("role"), this.element.removeAttribute("aria-label"), this.element.removeAttribute("aria-multiline")), typeof document < "u" && document.removeEventListener("mouseup", this.handleMouseUp), this.scrollbarHideTimeout && (window.clearTimeout(this.scrollbarHideTimeout), this.scrollbarHideTimeout = void 0), this.linkDetector && (this.linkDetector.dispose(), this.linkDetector = void 0), this.wasmTerm && (this.wasmTerm.free(), this.wasmTerm = void 0), this.ghostty = void 0, this.element = void 0, this.textarea = void 0;
  }
  /**
   * Assert terminal is open (throw if not)
   */
  assertOpen() {
    if (this.isDisposed)
      throw new Error("Terminal has been disposed");
    if (!this.isOpen)
      throw new Error("Terminal must be opened before use. Call terminal.open(parent) first.");
  }
  /**
   * Process mouse move for link detection (internal, called by throttled handler)
   */
  processMouseMove(A) {
    if (!this.canvas || !this.renderer || !this.linkDetector || !this.wasmTerm)
      return;
    const Q = this.canvas.getBoundingClientRect(), g = Math.floor((A.clientX - Q.left) / this.renderer.charWidth), C = Math.floor((A.clientY - Q.top) / this.renderer.charHeight);
    let I = 0, D = null;
    const o = this.getViewportY(), w = Math.max(0, Math.floor(o));
    if (w > 0) {
      const a = this.wasmTerm.getScrollbackLength();
      if (C < w) {
        const e = a - w + C;
        D = this.wasmTerm.getScrollbackLine(e);
      } else {
        const e = C - w;
        D = this.wasmTerm.getLine(e);
      }
    } else
      D = this.wasmTerm.getLine(C);
    D && g >= 0 && g < D.length && (I = D[g].hyperlink_id);
    const s = this.renderer.hoveredHyperlinkId || 0;
    I !== s && this.renderer.setHoveredHyperlinkId(I);
    const h = this.wasmTerm.getScrollbackLength();
    let N;
    const k = this.getViewportY(), t = Math.max(0, Math.floor(k));
    if (t > 0)
      if (C < t)
        N = h - t + C;
      else {
        const a = C - t;
        N = h + a;
      }
    else
      N = h + C;
    this.linkDetector.getLinkAt(g, N).then((a) => {
      var e, U, M, c;
      if (a !== this.currentHoveredLink) {
        (U = (e = this.currentHoveredLink) == null ? void 0 : e.hover) == null || U.call(e, !1), this.currentHoveredLink = a, (M = a == null ? void 0 : a.hover) == null || M.call(a, !0);
        const F = a ? "pointer" : "text";
        if (this.element && (this.element.style.cursor = F), this.canvas && (this.canvas.style.cursor = F), this.renderer)
          if (a) {
            const L = ((c = this.wasmTerm) == null ? void 0 : c.getScrollbackLength()) || 0, Z = this.getViewportY(), x = Math.max(0, Math.floor(Z)), T = a.range.start.y - L + x, d = a.range.end.y - L + x;
            T < this.rows && d >= 0 ? this.renderer.setHoveredLinkRange({
              startX: a.range.start.x,
              startY: Math.max(0, T),
              endX: a.range.end.x,
              endY: Math.min(this.rows - 1, d)
            }) : this.renderer.setHoveredLinkRange(null);
          } else
            this.renderer.setHoveredLinkRange(null);
      }
    }).catch((a) => {
      console.warn("Link detection error:", a);
    });
  }
  /**
   * Process scrollbar drag movement
   */
  processScrollbarDrag(A) {
    if (!this.canvas || !this.renderer || !this.wasmTerm || this.scrollbarDragStart === null)
      return;
    const Q = this.wasmTerm.getScrollbackLength();
    if (Q === 0)
      return;
    const g = this.canvas.getBoundingClientRect(), C = A.clientY - g.top - this.scrollbarDragStart, o = g.height - 4 * 2, w = this.rows, s = Q + w, h = Math.max(20, w / s * o), N = -C / (o - h), k = Math.round(N * Q), t = this.scrollbarDragStartViewportY + k;
    this.scrollToLine(Math.max(0, Math.min(Q, t)));
  }
  /**
   * Show scrollbar with fade-in and schedule auto-hide
   */
  showScrollbar() {
    this.scrollbarHideTimeout && (window.clearTimeout(this.scrollbarHideTimeout), this.scrollbarHideTimeout = void 0), this.scrollbarVisible ? this.scrollbarOpacity = 1 : (this.scrollbarVisible = !0, this.scrollbarOpacity = 0, this.fadeInScrollbar()), this.isDraggingScrollbar || (this.scrollbarHideTimeout = window.setTimeout(() => {
      this.hideScrollbar();
    }, this.SCROLLBAR_HIDE_DELAY_MS));
  }
  /**
   * Hide scrollbar with fade-out
   */
  hideScrollbar() {
    this.scrollbarHideTimeout && (window.clearTimeout(this.scrollbarHideTimeout), this.scrollbarHideTimeout = void 0), this.scrollbarVisible && this.fadeOutScrollbar();
  }
  /**
   * Fade in scrollbar
   */
  fadeInScrollbar() {
    const A = Date.now(), Q = () => {
      const g = Date.now() - A, E = Math.min(g / this.SCROLLBAR_FADE_DURATION_MS, 1);
      this.scrollbarOpacity = E, this.renderer && this.wasmTerm && this.renderer.render(this.wasmTerm, !1, this.viewportY, this, this.scrollbarOpacity), E < 1 && requestAnimationFrame(Q);
    };
    Q();
  }
  /**
   * Fade out scrollbar
   */
  fadeOutScrollbar() {
    const A = Date.now(), Q = this.scrollbarOpacity, g = () => {
      const E = Date.now() - A, C = Math.min(E / this.SCROLLBAR_FADE_DURATION_MS, 1);
      this.scrollbarOpacity = Q * (1 - C), this.renderer && this.wasmTerm && this.renderer.render(this.wasmTerm, !1, this.viewportY, this, this.scrollbarOpacity), C < 1 ? requestAnimationFrame(g) : (this.scrollbarVisible = !1, this.scrollbarOpacity = 0, this.renderer && this.wasmTerm && this.renderer.render(this.wasmTerm, !1, this.viewportY, this, 0));
    };
    g();
  }
  /**
   * Process any pending terminal responses and emit them via onData.
   *
   * This handles escape sequences that require the terminal to send a response
   * back to the PTY, such as:
   * - DSR 6 (cursor position): Shell sends \x1b[6n, terminal responds with \x1b[row;colR
   * - DSR 5 (operating status): Shell sends \x1b[5n, terminal responds with \x1b[0n
   *
   * Without this, shells like nushell that rely on cursor position queries
   * will hang waiting for a response that never comes.
   *
   * Note: We loop to read all pending responses, not just one. This is important
   * when multiple queries are processed in a single write() call (e.g., when
   * buffered data is written all at once during terminal initialization).
   */
  processTerminalResponses() {
    if (this.wasmTerm)
      for (; ; ) {
        const A = this.wasmTerm.readResponse();
        if (A === null)
          break;
        this.dataEmitter.fire(A);
      }
  }
  /**
   * Check for title changes in written data (OSC sequences)
   * Simplified implementation - looks for OSC 0, 1, 2
   */
  checkForTitleChange(A) {
    const Q = /\x1b\]([012]);([^\x07\x1b]*?)(?:\x07|\x1b\\)/g;
    let g = null;
    for (; (g = Q.exec(A)) !== null; ) {
      const E = g[1], C = g[2];
      (E === "0" || E === "2") && C !== this.currentTitle && (this.currentTitle = C, this.titleChangeEmitter.fire(C));
    }
  }
  // ============================================================================
  // Terminal Modes
  // ============================================================================
  /**
   * Query terminal mode state
   *
   * @param mode Mode number (e.g., 2004 for bracketed paste)
   * @param isAnsi True for ANSI modes, false for DEC modes (default: false)
   * @returns true if mode is enabled
   */
  getMode(A, Q = !1) {
    return this.assertOpen(), this.wasmTerm.getMode(A, Q);
  }
  /**
   * Check if bracketed paste mode is enabled
   */
  hasBracketedPaste() {
    return this.assertOpen(), this.wasmTerm.hasBracketedPaste();
  }
  /**
   * Check if focus event reporting is enabled
   */
  hasFocusEvents() {
    return this.assertOpen(), this.wasmTerm.hasFocusEvents();
  }
  /**
   * Check if mouse tracking is enabled
   */
  hasMouseTracking() {
    return this.assertOpen(), this.wasmTerm.hasMouseTracking();
  }
}
const EA = 2, CA = 1, IA = 15, DA = 100;
class wA {
  constructor() {
    this._isResizing = !1;
  }
  /**
   * Activate the addon (called by Terminal.loadAddon)
   */
  activate(A) {
    this._terminal = A;
  }
  /**
   * Dispose the addon and clean up resources
   */
  dispose() {
    this._resizeObserver && (this._resizeObserver.disconnect(), this._resizeObserver = void 0), this._resizeDebounceTimer && (clearTimeout(this._resizeDebounceTimer), this._resizeDebounceTimer = void 0), this._lastCols = void 0, this._lastRows = void 0, this._terminal = void 0;
  }
  /**
   * Fit the terminal to its container
   *
   * Calculates optimal dimensions and resizes the terminal.
   * Does nothing if dimensions cannot be calculated or haven't changed.
   */
  fit() {
    if (this._isResizing)
      return;
    const A = this.proposeDimensions();
    if (!A || !this._terminal)
      return;
    const Q = this._terminal, g = Q.cols, E = Q.rows;
    if (!(A.cols === this._lastCols && A.rows === this._lastRows || A.cols === g && A.rows === E)) {
      this._lastCols = A.cols, this._lastRows = A.rows, this._isResizing = !0;
      try {
        Q.resize && typeof Q.resize == "function" && Q.resize(A.cols, A.rows);
      } finally {
        setTimeout(() => {
          this._isResizing = !1;
        }, 50);
      }
    }
  }
  /**
   * Propose dimensions to fit the terminal to its container
   *
   * Calculates cols and rows based on:
   * - Terminal container element dimensions (clientWidth/Height)
   * - Terminal element padding
   * - Font metrics (character cell size)
   * - Scrollbar width reservation
   *
   * @returns Proposed dimensions or undefined if cannot calculate
   */
  proposeDimensions() {
    var e;
    if (!((e = this._terminal) != null && e.element))
      return;
    const Q = this._terminal.renderer;
    if (!Q || typeof Q.getMetrics != "function")
      return;
    const g = Q.getMetrics();
    if (!g || g.width === 0 || g.height === 0)
      return;
    const E = this._terminal.element;
    if (typeof E.clientWidth > "u")
      return;
    const C = window.getComputedStyle(E), I = Number.parseInt(C.getPropertyValue("padding-top")) || 0, D = Number.parseInt(C.getPropertyValue("padding-bottom")) || 0, o = Number.parseInt(C.getPropertyValue("padding-left")) || 0, w = Number.parseInt(C.getPropertyValue("padding-right")) || 0, s = E.clientWidth, h = E.clientHeight;
    if (s === 0 || h === 0)
      return;
    const N = s - o - w - IA, k = h - I - D, t = Math.max(EA, Math.floor(N / g.width)), a = Math.max(CA, Math.floor(k / g.height));
    return { cols: t, rows: a };
  }
  /**
   * Observe the terminal's container for resize events
   *
   * Sets up a ResizeObserver to automatically call fit() when the
   * container size changes. Resize events are debounced to avoid
   * excessive calls during window drag operations.
   *
   * Call dispose() to stop observing.
   */
  observeResize() {
    var A;
    (A = this._terminal) != null && A.element && (this._resizeObserver || (this._resizeObserver = new ResizeObserver((Q) => {
      this._isResizing || !Q[0] || (this._resizeDebounceTimer && clearTimeout(this._resizeDebounceTimer), this._resizeDebounceTimer = setTimeout(() => {
        this.fit();
      }, DA));
    }), this._resizeObserver.observe(this._terminal.element)));
  }
}
let R = null;
async function sA() {
  R || (R = await q.load());
}
function oA() {
  if (!R)
    throw new Error(
      `ghostty-web not initialized. Call init() before creating Terminal instances.
Example:
  import { init, Terminal } from "ghostty-web";
  await init();
  const term = new Terminal();

For tests, pass a Ghostty instance directly:
  import { Ghostty, Terminal } from "ghostty-web";
  const ghostty = await Ghostty.load();
  const term = new Terminal({ ghostty });`
    );
  return R;
}
export {
  BA as CanvasRenderer,
  G as CellFlags,
  O as DirtyState,
  J as EventEmitter,
  wA as FitAddon,
  q as Ghostty,
  P as GhosttyTerminal,
  _ as InputHandler,
  i as Key,
  u as KeyAction,
  W as KeyEncoder,
  H as KeyEncoderOption,
  $ as LinkDetector,
  r as Mods,
  AA as OSC8LinkProvider,
  gA as SelectionManager,
  iA as Terminal,
  QA as UrlRegexProvider,
  oA as getGhostty,
  sA as init
};
