// Eva scenario suite -- the rules of the test pages, kept apart from the pages so Node can test them
// (node tools/scenarios/pages/logic.test.js). No DOM here.
(function (root) {
  "use strict";

  // ---- chess: enough rules for mate-in-one puzzles (no castling, no en passant; pawns promote to queens)
  const FILES = "abcdefgh";

  function parseFen(fen) {
    const rows = fen.split(" ")[0].split("/");
    const b = [];
    for (const r of rows) {
      const row = [];
      for (const ch of r) {
        if (/\d/.test(ch)) for (let i = 0; i < +ch; i++) row.push(null);
        else row.push(ch);
      }
      b.push(row);
    }
    return b; // b[0] = rank 8
  }

  const isWhite = (p) => p && p === p.toUpperCase();
  const colorOf = (p) => (p ? (isWhite(p) ? "w" : "b") : null);
  const sq = (r, c) => FILES[c] + (8 - r);
  function rc(name) { return [8 - +name[1], FILES.indexOf(name[0])]; }
  const inside = (r, c) => r >= 0 && r < 8 && c >= 0 && c < 8;

  function pseudo(b, r, c) {
    const p = b[r][c];
    if (!p) return [];
    const me = colorOf(p), out = [], t = p.toLowerCase();
    const push = (rr, cc) => { if (inside(rr, cc) && colorOf(b[rr][cc]) !== me) out.push([rr, cc]); };
    const ray = (dr, dc) => {
      let rr = r + dr, cc = c + dc;
      while (inside(rr, cc)) {
        if (b[rr][cc]) { if (colorOf(b[rr][cc]) !== me) out.push([rr, cc]); break; }
        out.push([rr, cc]); rr += dr; cc += dc;
      }
    };
    if (t === "p") {
      const d = me === "w" ? -1 : 1, start = me === "w" ? 6 : 1;
      if (inside(r + d, c) && !b[r + d][c]) {
        out.push([r + d, c]);
        if (r === start && !b[r + 2 * d][c]) out.push([r + 2 * d, c]);
      }
      for (const dc of [-1, 1]) {
        const rr = r + d, cc = c + dc;
        if (inside(rr, cc) && b[rr][cc] && colorOf(b[rr][cc]) !== me) out.push([rr, cc]);
      }
    } else if (t === "n") {
      for (const [dr, dc] of [[1, 2], [2, 1], [-1, 2], [-2, 1], [1, -2], [2, -1], [-1, -2], [-2, -1]]) push(r + dr, c + dc);
    } else if (t === "k") {
      for (let dr = -1; dr <= 1; dr++) for (let dc = -1; dc <= 1; dc++) if (dr || dc) push(r + dr, c + dc);
    } else {
      const dirs = [];
      if (t === "r" || t === "q") dirs.push([1, 0], [-1, 0], [0, 1], [0, -1]);
      if (t === "b" || t === "q") dirs.push([1, 1], [1, -1], [-1, 1], [-1, -1]);
      for (const [dr, dc] of dirs) ray(dr, dc);
    }
    return out;
  }

  function apply(b, from, to) {
    const n = b.map((row) => row.slice());
    const [fr, fc] = from, [tr, tc] = to;
    let p = n[fr][fc];
    if (p.toLowerCase() === "p" && (tr === 0 || tr === 7)) p = isWhite(p) ? "Q" : "q";
    n[tr][tc] = p; n[fr][fc] = null;
    return n;
  }

  function inCheck(b, color) {
    let kr = -1, kc = -1;
    for (let r = 0; r < 8; r++) for (let c = 0; c < 8; c++) if (b[r][c] === (color === "w" ? "K" : "k")) { kr = r; kc = c; }
    for (let r = 0; r < 8; r++) for (let c = 0; c < 8; c++) {
      if (b[r][c] && colorOf(b[r][c]) !== color && pseudo(b, r, c).some(([a, d]) => a === kr && d === kc)) return true;
    }
    return false;
  }

  function legal(b, color) {
    const out = [];
    for (let r = 0; r < 8; r++) for (let c = 0; c < 8; c++) {
      if (colorOf(b[r][c]) !== color) continue;
      for (const to of pseudo(b, r, c)) if (!inCheck(apply(b, [r, c], to), color)) out.push([sq(r, c), sq(to[0], to[1])]);
    }
    return out;
  }

  function isMate(b, color) { return inCheck(b, color) && legal(b, color).length === 0; }

  // move "h6" -> "f7" by white: {ok, mate, reason, board}
  function chessMove(b, from, to, color) {
    color = color || "w";
    const ok = legal(b, color).some(([f, t]) => f === from && t === to);
    if (!ok) return { ok: false, mate: false, reason: "illegal", board: b };
    const n = apply(b, rc(from), rc(to));
    const other = color === "w" ? "b" : "w";
    return { ok: true, mate: isMate(n, other), check: inCheck(n, other), board: n };
  }

  const PUZZLES = [
    { fen: "6k1/5ppp/8/8/8/8/5PPP/R5K1 w - - 0 1", hint: "back rank" },
    { fen: "k7/8/1K6/8/8/8/8/7Q w - - 0 1", hint: "queen and king" },
    { fen: "r5rk/6pp/7N/8/8/8/8/6K1 w - - 0 1", hint: "knight" },
  ];
  const PIECE_NAMES = { p: "pawn", n: "knight", b: "bishop", r: "rook", q: "queen", k: "king" };
  function squareLabel(b, name) {
    const [r, c] = rc(name), p = b[r][c];
    return p ? `${name} ${isWhite(p) ? "white" : "black"} ${PIECE_NAMES[p.toLowerCase()]}` : `${name} empty`;
  }

  // ---- 2048 ----------------------------------------------------------------------------------------
  function slideRow(row) {
    const t = row.filter((v) => v), o = []; let gained = 0;
    for (let i = 0; i < t.length; i++) {
      if (t[i] === t[i + 1]) { o.push(t[i] * 2); gained += t[i] * 2; i++; } else o.push(t[i]);
    }
    while (o.length < 4) o.push(0);
    return [o, gained];
  }
  function move2048(B, dir) {
    let b = B.map((r) => r.slice()), gained = 0;
    const T = (m) => m[0].map((_, i) => m.map((r) => r[i]));
    if (dir === "up" || dir === "down") b = T(b);
    if (dir === "right" || dir === "down") b = b.map((r) => r.reverse());
    b = b.map((r) => { const [o, g] = slideRow(r); gained += g; return o; });
    if (dir === "right" || dir === "down") b = b.map((r) => r.reverse());
    if (dir === "up" || dir === "down") b = T(b);
    return { board: b, gained, moved: JSON.stringify(b) !== JSON.stringify(B) };
  }
  function canMove2048(B) {
    for (let i = 0; i < 4; i++) for (let j = 0; j < 4; j++) {
      if (!B[i][j]) return true;
      if (j < 3 && B[i][j] === B[i][j + 1]) return true;
      if (i < 3 && B[i][j] === B[i + 1][j]) return true;
    }
    return false;
  }
  // a seeded random generator so one seed gives one game
  function rng(seed) {
    let s = (seed >>> 0) || 1;
    return () => { s ^= s << 13; s >>>= 0; s ^= s >>> 17; s ^= s << 5; s >>>= 0; return s / 4294967296; };
  }
  function addTile(B, rand) {
    const e = [];
    B.forEach((r, i) => r.forEach((v, j) => { if (!v) e.push([i, j]); }));
    if (!e.length) return B;
    const [i, j] = e[Math.floor(rand() * e.length)];
    B[i][j] = rand() < 0.9 ? 2 : 4;
    return B;
  }

  // ---- word game -------------------------------------------------------------------------------------
  const WORDS = ["crane", "slate", "pride", "mango", "train", "brick", "plumb", "ghost", "flint", "shard",
    "quilt", "vapor", "lemon", "civic", "draft", "night", "ocean", "proud", "spice", "tiger", "wheat",
    "zebra", "amber", "blaze", "cloud", "dwarf", "eagle", "frost", "grape", "honey"];
  function score(guess, secret) {
    guess = guess.toLowerCase(); secret = secret.toLowerCase();
    const res = Array(5).fill("absent"), left = {};
    for (let i = 0; i < 5; i++) {
      if (guess[i] === secret[i]) res[i] = "correct";
      else left[secret[i]] = (left[secret[i]] || 0) + 1;
    }
    for (let i = 0; i < 5; i++) {
      if (res[i] !== "correct" && left[guess[i]]) { res[i] = "present"; left[guess[i]]--; }
    }
    return res;
  }
  const ORD = ["1st", "2nd", "3rd", "4th", "5th"];
  function tileLabel(i, letter, state) {
    if (!letter) return `${ORD[i]} letter, empty`;
    return state ? `${ORD[i]} letter, ${letter.toUpperCase()}, ${state}` : `${ORD[i]} letter, ${letter.toUpperCase()}`;
  }

  // ---- the shop and the trip ----------------------------------------------------------------------------
  const PRODUCTS = [
    { id: "milk", name: "Milk (1 L)", price: 62 }, { id: "bread", name: "Brown bread", price: 45 },
    { id: "white-bread", name: "White bread", price: 40 }, { id: "bananas", name: "Bananas", price: 8 },
    { id: "eggs", name: "Eggs (12)", price: 96 }, { id: "rice", name: "Basmati rice (1 kg)", price: 140 },
    { id: "dal", name: "Toor dal (1 kg)", price: 165 }, { id: "tomatoes", name: "Tomatoes (500 g)", price: 30 },
    { id: "onions", name: "Onions (1 kg)", price: 38 }, { id: "curd", name: "Curd (400 g)", price: 48 },
    { id: "butter", name: "Butter (100 g)", price: 58 }, { id: "tea", name: "Tea (250 g)", price: 130 },
  ];
  function cartTotal(cart) {
    return Object.entries(cart).reduce((s, [id, q]) => s + (PRODUCTS.find((p) => p.id === id) || { price: 0 }).price * q, 0);
  }
  const FLIGHTS = [
    { id: "6E-201", dep: "06:10", arr: "08:20", stops: 0, price: 4890 },
    { id: "AI-765", dep: "09:35", arr: "11:50", stops: 0, price: 5420 },
    { id: "6E-519", dep: "10:05", arr: "14:40", stops: 1, price: 4310 },
    { id: "QP-118", dep: "13:20", arr: "15:30", stops: 0, price: 5150 },
    { id: "SG-404", dep: "18:45", arr: "21:05", stops: 0, price: 5990 },
  ];
  const HOTELS = [
    { id: "h-lake", name: "Lakeview Inn", rating: 3.8, price: 3200 },
    { id: "h-orchid", name: "Orchid Residency", rating: 4.2, price: 4600 },
    { id: "h-pearl", name: "Pearl Grand", rating: 4.6, price: 7800 },
    { id: "h-banjara", name: "Banjara Suites", rating: 4.1, price: 4150 },
    { id: "h-city", name: "City Stay", rating: 4.4, price: 5600 },
  ];

  const api = { parseFen, chessMove, legal, isMate, inCheck, squareLabel, PUZZLES, rc, sq,
    move2048, canMove2048, rng, addTile, WORDS, score, tileLabel, PRODUCTS, cartTotal, FLIGHTS, HOTELS };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.EvaLab = api;
})(this);
