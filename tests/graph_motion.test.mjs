import assert from "node:assert/strict";
import test from "node:test";
import {startDrag,renderGraph} from "../templates/dashboard/graph.js";

function chain(count) {
  const nodes = Array.from({length:count}, (_, i) => ({
    x:0, y:i * 60, calls:new Set(), callers:new Set()
  }));
  for (let i = 1; i < count; i++) {
    nodes[i - 1].calls.add(nodes[i]);
    nodes[i].callers.add(nodes[i - 1]);
  }
  return nodes;
}

function settle(motion) {
  for (let i = 0; i < 300; i++) {
    if (!motion.tick()) return;
  }
  assert.fail("Motion did not settle");
}

test("callers and callees follow the pointer with less motion at each hop", () => {
  const [caller, root, callee, leaf] = chain(4);
  const motion = startDrag(root);
  motion.move(40, 0);
  assert.equal(root.x, 40);
  assert(motion.tick());
  const first = caller.x;
  assert(first > 0 && first < root.x);
  assert(callee.x > 0 && callee.x < root.x);
  settle(motion);
  assert(caller.x > first && caller.x < root.x);
  assert(leaf.x > 0 && leaf.x < callee.x);
  assert.equal(root.x, 40);
  assert.equal(root.y, 60);
});

test("recursive calls and direction changes do not amplify motion", () => {
  const [root, neighbor] = chain(2);
  root.calls.add(root);
  root.callers.add(root);
  neighbor.calls.add(root);
  root.callers.add(neighbor);
  const motion = startDrag(root);
  motion.move(120, 10);
  motion.tick();
  motion.move(-180, -30);
  settle(motion);
  assert.equal(root.x, -60);
  assert.equal(root.y, -20);
  assert(neighbor.x < 0 && neighbor.x > root.x);
  assert(neighbor.y < 60 && neighbor.y > 40);
});

test("isolated functions can be moved without starting an animation loop", () => {
  const [root] = chain(1);
  const motion = startDrag(root);
  motion.move(-10, 30);
  assert.equal(motion.tick(), false);
  assert.equal(root.x, -10);
  assert.equal(root.y, 30);
});

function graphBrowser(t) {
  const frames = [];
  const circles = [];
  const context = {
    clearRect() {circles.length = 0;},
    arc(x, y) {circles.push([x,y]);},
    measureText(text) {return {width:text.length * 7};},
    moveTo() {}, lineTo() {}, stroke() {}, beginPath() {}, fill() {}, fillText() {}, setTransform() {}
  };
  const elements = [];
  function createElement(tag) {
    const element = {
      tag, value:"", isConnected:true, clientWidth:900, clientHeight:600, children:[],
      append(...items) {this.children.push(...items);},
      replaceChildren() {this.children = [];},
      getContext() {return context;},
      addEventListener() {}, setPointerCapture() {}, setAttribute() {}, focus() {}
    };
    elements.push(element);
    return element;
  }
  const browser = {
    window:{devicePixelRatio:1}, document:{createElement},
    requestAnimationFrame:fn => frames.push(fn),
    ResizeObserver:class {
      constructor(callback) {this.observe = callback;}
    }
  };
  for (const [key,value] of Object.entries(browser)) {
    const previous = Object.getOwnPropertyDescriptor(globalThis,key);
    t.after(() => {
      if (previous) Object.defineProperty(globalThis,key,previous);
      else delete globalThis[key];
    });
    globalThis[key] = value;
  }
  function flush() {
    let count = 0;
    while (frames.length) {
      assert(++count < 500);
      frames.shift()();
    }
  }
  return {createElement, elements, circles, flush};
}

test("dragging on the canvas moves only the connected group", t => {
  const {createElement, elements, circles, flush} = graphBrowser(t);
  const nodes = ["a","b","c","d","e","f"].map(id => ({id,name:id}));
  const edges = ["ab","bc","de"].map(([source,target]) => ({source,target}));
  renderGraph(createElement("div"), {nodes,edges,commit_sha:"abc1234"}, "org", "repo");
  flush();
  assert.equal(circles.length, 5);
  assert(elements.find(el => el.className === "graph-info").hidden);
  const canvas = elements.find(el => el.tag === "canvas");
  const before = circles.slice();
  const event = {pointerId:1,button:0,offsetX:before[1][0],offsetY:before[1][1]};
  canvas.onpointerdown(event);
  event.offsetX += 40;
  canvas.onpointermove(event);
  canvas.onpointerup(event);
  flush();
  assert(Math.abs(circles[1][0] - event.offsetX) < .01);
  assert(circles[0][0] > before[0][0] && circles[2][0] > before[2][0]);
  assert.deepEqual(circles.slice(3), before.slice(3));
});

test("asymmetric star neighbors settle with distinct displacements when dragged horizontally", () => {
  const [root, b] = chain(2);
  const [a] = chain(1);
  const [c] = chain(1);
  a.x = 60;
  c.x = -36;
  c.y = -48;
  root.calls.add(a);
  a.callers.add(root);
  root.calls.add(c);
  c.callers.add(root);
  const start = [a, b, c].map(({x, y}) => ({x, y}));
  const motion = startDrag(root, [root, a, b, c]);
  motion.move(40, 0);
  settle(motion);
  const [da, db, dc] = [a, b, c].map((node, i) => [node.x - start[i].x, node.y - start[i].y]);
  for (const [u, v] of [[da, db], [db, dc], [da, dc]]) {
    assert(Math.hypot(u[0] - v[0], u[1] - v[1]) > .1);
  }
});

test("moving a dragged node onto an unlinked node separates them", () => {
  const [root] = chain(1);
  const [other] = chain(1);
  other.x = 40;
  const motion = startDrag(root, [root, other]);
  motion.move(40, 0);
  settle(motion);
  assert(Math.hypot(root.x - other.x, root.y - other.y) >= 12);
});

test("a file graph shows only exact-path functions, including isolated ones", t => {
  const {createElement, elements, circles, flush} = graphBrowser(t);
  const file = "pkg/sub & #/foo.py";
  const clearHref = "/dashboard/org/repo?severity=high&view=graph";
  const nodes = [
    ["inside", file], ["isolated", file], ["outside", "pkg/foo.py"],
    ["nested", "nested/" + file], ["different_case", file.toUpperCase()]
  ].map(([id, path]) => ({id, name:id, qualname:id, file:path, line:34}));
  const edges = [{source:"inside", target:"outside"}, {source:"outside", target:"nested"}];

  renderGraph(createElement("div"), {nodes, edges, commit_sha:"abc1234"}, "org", "repo", {file, clearHref});
  flush();

  assert.equal(circles.length, 3);
  assert.equal(elements.find(el => el.className === "graph-stats").textContent, "3 functions · 2 links");
  const info = elements.find(el => el.className === "graph-info");
  assert.equal(info.hidden, false);
  assert.equal(info.children[0].textContent, file);
  assert.equal(info.children[1].href, clearHref);
  const group = info.children[2];
  assert.deepEqual(group.children.slice(1).map(el => el.textContent), ["inside", "isolated"]);

  group.children[1].onclick();
  assert.equal(info.children.find(el => el.target === "_blank").href,
    "https://github.com/org/repo/blob/abc1234/pkg/sub%20%26%20%23/foo.py#L34");
  const calls = info.children.filter(el => el.tag === "section")[1];
  assert.equal(calls.children[0].textContent, "Calls · 1");
  calls.children[1].onclick();
  assert.equal(info.children.find(el => el.tag === "h2").textContent, "outside");
  info.children[0].onclick();
  assert.equal(info.children[0].textContent, file);
  elements.find(el => el.className === "graph-close").onclick();
  assert.equal(info.hidden, true);
});

test("a missing file explains the snapshot and lets the user clear the filter", t => {
  const {createElement} = graphBrowser(t);
  const file = "new/<file>.py";
  const clearHref = "/dashboard/org/repo?view=graph";
  const root = createElement("div");
  renderGraph(root, {nodes:[], edges:[], commit_sha:"abc1234"}, "org", "repo", {file, clearHref});
  const [heading, detail, clear] = root.children[0].children;
  assert.equal(heading.textContent, "File not indexed");
  assert.match(detail.textContent, /new\/<file>\.py.*indexed snapshot/);
  assert.equal(clear.href, clearHref);
});
