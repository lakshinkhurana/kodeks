function el(tag, text, className) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text) node.textContent = text;
  return node;
}

function control(text, action, label = text) {
  const button = el("button", text);
  button.type = "button";
  button.setAttribute("aria-label", label);
  button.title = label;
  button.onclick = action;
  return button;
}

function network(data) {
  const nodes = data.nodes.map((node, i) => {
    const radius = 26 * Math.sqrt(i);
    const angle = i * 2.4;
    return {...node, x: radius * Math.cos(angle), y: radius * Math.sin(angle),
      callers: new Set(), calls: new Set(), vx: 0, vy: 0};
  });
  const byId = new Map(nodes.map(node => [node.id, node]));
  const edges = data.edges.map(edge => {
    const from = byId.get(edge.source);
    const to = byId.get(edge.target);
    from.calls.add(to);
    to.callers.add(from);
    return {from, to};
  });
  for (const node of nodes) {
    node.degree = node.calls.size + node.callers.size;
    node.radius = 3 + Math.min(8, Math.sqrt(node.degree) * 1.5);
  }
  return {nodes, edges};
}

// Limit repulsion to neighboring cells so large snapshots avoid all-pairs work.
function relax(nodes, edges, heat) {
  const grid = new Map();
  for (const node of nodes) {
    const col = Math.floor(node.x / 90);
    const row = Math.floor(node.y / 90);
    for (let y = row - 1; y <= row + 1; y++) {
      for (let x = col - 1; x <= col + 1; x++) {
        const cell = grid.get(y * 65536 + x);
        if (!cell) continue;
        for (const other of cell) {
          const dx = node.x - other.x;
          const dy = node.y - other.y;
          const distance = Math.max(1, Math.hypot(dx, dy));
          if (distance > 90) continue;
          const force = Math.min(8, (90 - distance) * 3 / distance) / distance;
          node.vx += dx * force;
          node.vy += dy * force;
          other.vx -= dx * force;
          other.vy -= dy * force;
        }
      }
    }
    const key = row * 65536 + col;
    if (!grid.has(key)) grid.set(key, []);
    grid.get(key).push(node);
  }
  for (const {from, to} of edges) {
    const dx = to.x - from.x;
    const dy = to.y - from.y;
    const distance = Math.max(1, Math.hypot(dx, dy));
    const pull = (distance - 68) * .09 / distance;
    from.vx += dx * pull;
    from.vy += dy * pull;
    to.vx -= dx * pull;
    to.vy -= dy * pull;
  }
  for (const node of nodes) {
    node.vx = (node.vx - node.x * .009) * .64;
    node.vy = (node.vy - node.y * .009) * .64;
    const step = Math.min(1, 18 / Math.max(1, Math.hypot(node.vx, node.vy))) * heat;
    node.x += step * node.vx;
    node.y += step * node.vy;
  }
}

export function renderGraph(root, data, owner, repo) {
  if (!data.nodes.length) {
    const empty = el("section", "", "message");
    empty.append(el("h2", data.commit_sha ? "No Python functions found" : "No index available yet"),
      el("p", "Kodeks indexes Python functions when you push to the default branch or open a Python pull request."));
    root.append(empty);
    return;
  }
  const {nodes, edges} = network(data);
  const ranked = [...nodes].sort((a, b) => b.degree - a.degree || a.id.localeCompare(b.id));
  const layout = el("section", "", "graph");
  const stage = el("div", "", "graph-stage");
  const canvas = el("canvas");
  canvas.tabIndex = 0;
  canvas.setAttribute("aria-label", "Function graph. Arrow keys pan, plus and minus zoom. Search to select a function.");
  const context = canvas.getContext("2d");
  const tools = el("div", "", "graph-controls");
  const sidebar = el("div", "", "graph-panel");
  const search = el("input");
  search.type = "search";
  search.placeholder = "Find a function or file";
  search.setAttribute("aria-label", search.placeholder);
  const panel = el("div", "", "graph-info");
  const stats = el("div", "", "graph-stats");
  stats.append(el("span", nodes.length + " functions · " + edges.length + " connections"),
    el("span", data.commit_sha.slice(0, 7)));
  sidebar.append(search, panel);
  tools.append(control("−", () => zoom(.75), "Zoom out"), control("+", () => zoom(1.33), "Zoom in"),
    control("Fit", fit, "Fit graph"));
  stage.append(canvas, tools, stats);
  layout.append(stage, sidebar);
  root.append(layout);
  if (data.truncated) root.append(el("p", "Showing a limited snapshot of this large repository.", "graph-note"));

  let width, height, scale, left, top, drag, hover, selected;
  const screenX = node => left + node.x * scale;
  const screenY = node => top + node.y * scale;
  const size = node => Math.max(2.5, node.radius * Math.min(1.5, Math.sqrt(scale)));

  function fit() {
    const xs = nodes.map(node => node.x);
    const ys = nodes.map(node => node.y);
    const minX = Math.min(...xs), maxX = Math.max(...xs);
    const minY = Math.min(...ys), maxY = Math.max(...ys);
    scale = Math.min(2, (width - 72) / Math.max(1, maxX - minX), (height - 115) / Math.max(1, maxY - minY));
    left = (width - (minX + maxX) * scale) / 2;
    top = (height - (minY + maxY) * scale) / 2;
    draw();
  }

  function zoom(factor, x = width / 2, y = height / 2) {
    const next = Math.min(6, Math.max(.04, scale * factor));
    left = x + (left - x) * next / scale;
    top = y + (top - y) * next / scale;
    scale = next;
    draw();
  }

  function draw() {
    const focus = hover || selected;
    const adjacent = node => focus && (focus.callers.has(node) || focus.calls.has(node));
    context.clearRect(0, 0, width, height);
    for (const {from, to} of edges) {
      const active = focus === from || focus === to;
      const color = active ? (from === focus ? "#d4ff00" : "#80caff") : focus ? "#202733" : "#384353";
      context.strokeStyle = color;
      context.lineWidth = active ? 1.6 : .8;
      const x = screenX(to), y = screenY(to);
      const angle = Math.atan2(y - screenY(from), x - screenX(from));
      context.beginPath();
      if (from === to) context.arc(x + size(to), y - size(to), size(to), 0, 2 * Math.PI);
      else {
        context.moveTo(screenX(from), screenY(from));
        context.lineTo(x, y);
      }
      context.stroke();
      if (active && from !== to) {
        const tipX = x - Math.cos(angle) * (size(to) + 2);
        const tipY = y - Math.sin(angle) * (size(to) + 2);
        context.beginPath();
        context.moveTo(tipX, tipY);
        for (const offset of [-.48, .48]) {
          context.lineTo(tipX - 8 * Math.cos(angle + offset), tipY - 8 * Math.sin(angle + offset));
        }
        context.fillStyle = color;
        context.fill();
      }
    }

    for (const node of nodes) {
      const x = screenX(node), y = screenY(node);
      context.fillStyle = node === focus ? "#d4ff00" : adjacent(node) ? "#f4f8ff" :
        focus ? "#424e62" : node.degree ? "#b5c3d7" : "#64748b";
      context.beginPath();
      context.arc(x, y, size(node), 0, Math.PI * 2);
      context.fill();
      if (node === focus) {
        context.beginPath();
        context.arc(x, y, size(node) + 5, 0, Math.PI * 2);
        context.strokeStyle = "#d4ff00";
        context.lineWidth = 1;
        context.stroke();
      }
    }
    context.font = "12px 'JetBrains Mono', monospace";
    context.textAlign = "center";
    const labels = [];
    const candidates = focus ? [focus, ...new Set([...focus.calls, ...focus.callers])] : ranked;
    for (const node of candidates) {
      if (labels.length >= 45) break;
      const y = screenY(node) + size(node) + 19;
      const text = node.name.length > 30 ? node.name.slice(0, 28) + "…" : node.name + "()";
      const half = context.measureText(text).width / 2 + 5;
      const x = Math.max(half, Math.min(width - half, screenX(node)));
      if (screenX(node) < 0 || screenX(node) > width || y < 14 || y > height - 4) continue;
      if (labels.some(box => Math.abs(box.x - x) < box.half + half && Math.abs(box.y - y) < 18)) continue;
      labels.push({x, y, half});
      context.lineWidth = 4;
      context.strokeStyle = "#0c0e14";
      context.strokeText(text, x, y);
      context.fillStyle = node === focus ? "#d4ff00" : "#c6cfde";
      context.fillText(text, x, y);
    }
  }

  function list(title, collection) {
    const group = el("section");
    group.append(el("h3", title + " · " + collection.size));
    for (const node of collection) {
      const item = control(node.qualname, () => select(node, true), node.id);
      item.append(el("small", node.file + ":" + node.line));
      group.append(item);
    }
    panel.append(group);
  }

  function select(node, center = false) {
    selected = node;
    hover = null;
    search.value = "";
    panel.replaceChildren();
    if (!node) {
      list("Functions", new Set(ranked));
    } else {
      if (center) {
        scale = Math.max(1, scale);
        left = width / 2 - node.x * scale;
        top = height / 2 - node.y * scale;
      }
      const source = el("a", node.file + ":" + node.line + " ↗");
      source.href = "https://github.com/" + owner + "/" + repo + "/blob/" + encodeURIComponent(data.commit_sha)
        + "/" + node.file.split("/").map(encodeURIComponent).join("/") + "#L" + node.line;
      source.target = "_blank";
      source.rel = "noopener noreferrer";
      panel.append(control("← All functions", () => select(null)), el("h2", node.qualname));
      if (node.file) panel.append(source);
      list("Called by", node.callers);
      list("Calls", node.calls);
    }
    panel.scrollTop = 0;
    draw();
  }

  search.oninput = () => {
    const term = search.value.trim().toLowerCase();
    selected = hover = null;
    panel.replaceChildren();
    const matches = ranked.filter(node => (node.id + " " + node.file).toLowerCase().includes(term));
    list(term ? "Matches" : "Functions", new Set(matches));
    if (!matches.length) panel.append(el("p", "No matching functions."));
    draw();
  };
  search.onkeydown = event => {
    if (event.key === "Enter") panel.querySelector("button")?.click();
    if (event.key === "Escape") select(null);
  };

  function hit(x, y) {
    let closest, distance = Infinity;
    for (const node of nodes) {
      const delta = Math.hypot(x - screenX(node), y - screenY(node));
      if (delta < distance && delta <= size(node) + 7) {
        closest = node;
        distance = delta;
      }
    }
    return closest;
  }
  canvas.onpointerdown = event => {
    if (drag || event.button !== 0) return;
    canvas.setPointerCapture(event.pointerId);
    const x = event.offsetX, y = event.offsetY;
    drag = {id:event.pointerId, x, y, node:hit(x, y), moved:false};
  };
  canvas.onpointermove = event => {
    if (!drag) {
      const node = hit(event.offsetX, event.offsetY);
      if (hover !== node) {
        hover = node;
        canvas.classList.toggle("pointing", Boolean(node));
        draw();
      }
      return;
    }
    if (event.pointerId !== drag.id) return;
    const dx = event.offsetX - drag.x, dy = event.offsetY - drag.y;
    if (!drag.moved && Math.hypot(dx, dy) < 4) return;
    drag.moved = true;
    if (drag.node) {
      drag.node.x += dx / scale;
      drag.node.y += dy / scale;
    } else {
      left += dx;
      top += dy;
    }
    drag.x = event.offsetX;
    drag.y = event.offsetY;
    draw();
  };
  canvas.onpointerup = event => {
    if (event.pointerId !== drag?.id) return;
    if (!drag.moved) select(drag.node);
    drag = null;
  };
  canvas.onlostpointercapture = () => { drag = null; };
  canvas.onpointerleave = () => { hover = null; draw(); };
  canvas.addEventListener("wheel", event => {
    event.preventDefault();
    zoom(Math.exp(-event.deltaY * .0016), event.offsetX, event.offsetY);
  }, {passive:false});
  canvas.onkeydown = event => {
    if (event.key === "Escape") select(null);
    else if (event.key === "+" || event.key === "=") zoom(1.3);
    else if (event.key === "-") zoom(.77);
    else if (event.key === "Home") fit();
    else {
      const move = {ArrowUp:[0,40], ArrowDown:[0,-40], ArrowLeft:[40,0], ArrowRight:[-40,0]}[event.key];
      if (!move) return;
      left += move[0];
      top += move[1];
      draw();
    }
    event.preventDefault();
  };

  let iteration = 0;
  function settle() {
    if (!root.isConnected || !layout.isConnected) return;
    const deadline = performance.now() + 9;
    while (iteration < 90 && performance.now() < deadline) {
      relax(nodes, edges, 1 - iteration++ / 90);
    }
    fit();
    if (iteration < 90) requestAnimationFrame(settle);
  }
  const resize = new ResizeObserver(() => {
    width = stage.clientWidth;
    height = stage.clientHeight;
    const ratio = Math.min(2, window.devicePixelRatio || 1);
    canvas.width = width * ratio;
    canvas.height = height * ratio;
    context.setTransform(ratio, 0, 0, ratio, 0, 0);
    fit();
    if (!iteration) {
      select(null);
      settle();
    }
  });
  resize.observe(stage);
}
