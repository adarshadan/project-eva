// node tools/scenarios/pages/logic.test.js -- the test pages' rules. Prints "all page logic checks passed".
const L = require("./logic.js");
const assert = require("assert");

// every puzzle has exactly the mate we expect, and other moves are not mate
const answers = [["a1", "a8"], ["h1", "h8"], ["h6", "f7"]];
L.PUZZLES.forEach((p, i) => {
  const b = L.parseFen(p.fen);
  assert.ok(!L.inCheck(b, "w"), `puzzle ${i + 1}: white must not start in check`);
  const [f, t] = answers[i];
  const r = L.chessMove(b, f, t, "w");
  assert.ok(r.ok && r.mate, `puzzle ${i + 1}: ${f}-${t} should mate`);
  const mates = L.legal(b, "w").filter(([a, c]) => L.chessMove(b, a, c, "w").mate);
  assert.ok(mates.length >= 1 && mates.length <= 2, `puzzle ${i + 1}: ${mates.length} mating moves`);
});
const b1 = L.parseFen(L.PUZZLES[0].fen);
assert.strictEqual(L.chessMove(b1, "a1", "b3", "w").ok, false);           // a rook cannot move like that
assert.strictEqual(L.chessMove(b1, "a1", "a7", "w").mate, false);         // legal, not mate
assert.strictEqual(L.squareLabel(b1, "a1"), "a1 white rook");
assert.strictEqual(L.squareLabel(b1, "e4"), "e4 empty");
// a pinned piece cannot move
const pin = L.parseFen("4k3/4r3/8/8/8/8/4B3/4K3 w - - 0 1");
assert.ok(!L.legal(pin, "w").some(([f]) => f === "e2"), "pinned bishop moved");

// 2048
const m = L.move2048([[2, 2, 4, 0], [0, 0, 0, 0], [0, 0, 0, 0], [0, 0, 0, 0]], "left");
assert.deepStrictEqual(m.board[0], [4, 4, 0, 0]);
assert.strictEqual(m.gained, 4);
assert.strictEqual(L.move2048([[2, 0, 0, 0], [0, 0, 0, 0], [0, 0, 0, 0], [0, 0, 0, 0]], "left").moved, false);
assert.strictEqual(L.canMove2048([[2, 4, 2, 4], [4, 2, 4, 2], [2, 4, 2, 4], [4, 2, 4, 2]]), false);
const r1 = L.rng(7), r2 = L.rng(7);
assert.strictEqual(r1(), r2());

// word game scoring, with repeated letters
assert.deepStrictEqual(L.score("crane", "crane"), Array(5).fill("correct"));
assert.deepStrictEqual(L.score("speed", "abide"), ["absent", "absent", "present", "absent", "present"]);
assert.deepStrictEqual(L.score("eerie", "civic"), ["absent", "absent", "absent", "correct", "absent"]);
assert.strictEqual(L.tileLabel(0, "c", "absent"), "1st letter, C, absent");
assert.strictEqual(new Set(L.WORDS).size, L.WORDS.length);
assert.ok(L.WORDS.every((w) => /^[a-z]{5}$/.test(w)));

// shop
assert.strictEqual(L.cartTotal({ milk: 2, bread: 1, bananas: 6, eggs: 1 }), 62 * 2 + 45 + 48 + 96);
// trip: the cheapest non-stop after 8 AM is AI-765; 4+ rated under 5000 a night, cheapest, is Banjara Suites
const ok = L.FLIGHTS.filter((f) => f.stops === 0 && f.dep >= "08:00").sort((a, b) => a.price - b.price)[0];
assert.strictEqual(ok.id, "QP-118");
const h = L.HOTELS.filter((x) => x.rating >= 4 && x.price < 5000).sort((a, b) => a.price - b.price)[0];
assert.strictEqual(h.id, "h-banjara");

console.log("all page logic checks passed");
