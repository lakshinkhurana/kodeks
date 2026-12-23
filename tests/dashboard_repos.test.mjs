import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import test from "node:test";
import {runInNewContext} from "node:vm";

const script = readFileSync(new URL("../templates/dashboard/dashboard.js", import.meta.url), "utf8");
const repos = [
  {full_name:"Beta/Tools", open_count:3, last_review_at:null},
  {full_name:"Alpha/Tools", open_count:3, last_review_at:"2025-01-01T00:00:00Z"},
  {full_name:"Alpha/Notes", open_count:0, last_review_at:null},
  {full_name:"Beta/Lib", open_count:1, last_review_at:"2025-02-01T00:00:00Z"},
  {full_name:"Alpha/Core", open_count:1, last_review_at:"2025-02-01T00:00:00Z"}
];

class Element {
  children = [];
  attributes = new Map();
  events = new Map();
  text = "";
  value = "";

  constructor(tag) {
    this.tag = tag;
  }

  get textContent() {
    return this.text + this.children.map(child => child.textContent ?? child).join("");
  }

  set textContent(text) {
    this.text = String(text);
    this.children = [];
  }

  get selectedIndex() {
    return this.children.findIndex(child => child.value === this.value);
  }

  append(...children) { this.children.push(...children); }
  replaceChildren(...children) { this.children = children; }
  setAttribute(name, value) { this.attributes.set(name, value); }
  removeAttribute(name) { this.attributes.delete(name); }
  addEventListener(name, handler) { this.events.set(name, handler); }
  trigger(name) { this.events.get(name)(); }
  focus() { this.focused = true; }
}

async function dashboard({installed = repos, url = "https://example.test/dashboard"} = {}) {
  const nodes = Object.fromEntries(["#heading", "#filters", "#results", "#notice", "#login"]
    .map(id => [id, new Element("div")]));
  const requests = [];
  const state = {key:"preserved"};
  let current = new URL(url);
  await runInNewContext(script, {
    document: {querySelector: id => nodes[id], createElement: tag => new Element(tag)},
    window: {addEventListener() {}},
    URL, URLSearchParams, AbortController,
    get location() { return current; },
    history: {
      state,
      replaceState(previous, _, next) {
        assert.equal(previous, state);
        current = new URL(next);
      }
    },
    async fetch(path) {
      requests.push(path);
      assert.ok(["/api/session", "/api/repos"].includes(path));
      return {ok:true, json: async () => path === "/api/repos" ? {repos:installed} : {login:"example"}};
    }
  });
  const [toolbar, feedback, list] = nodes["#results"].children;
  const [search, sort] = toolbar.children.map(label => label.children[0]);
  return {
    toolbar, search, sort, feedback, list, requests,
    get url() { return current.href; },
    rows: () => list.children.filter(row => row.className === "repo").map(row => row.href)
  };
}

const repoLinks = (...names) => names.map(name => "/dashboard/" + name);

test("matches owner, repository, and full names and announces counts", async () => {
  const page = await dashboard();
  assert.match(page.toolbar.children[0].textContent, /Find a repository/);
  assert.match(page.toolbar.children[1].textContent, /Sort by/);
  assert.equal(page.search.type, "search");
  assert.equal(page.feedback.attributes.get("role"), "status");
  assert.equal(page.feedback.textContent, "5 of 5 repositories");
  assert.deepEqual(page.rows(), repoLinks("Alpha/Core", "Alpha/Notes", "Alpha/Tools", "Beta/Lib", "Beta/Tools"));

  page.search.value = "  aLpHA ";
  page.search.trigger("input");
  assert.deepEqual(page.rows(), repoLinks("Alpha/Core", "Alpha/Notes", "Alpha/Tools"));
  assert.equal(page.feedback.textContent, "3 of 5 repositories");

  page.search.value = "tools";
  page.search.trigger("input");
  assert.deepEqual(page.rows(), repoLinks("Alpha/Tools", "Beta/Tools"));

  page.search.value = "BeTa / tools";
  page.search.trigger("input");
  assert.deepEqual(page.rows(), repoLinks("Beta/Tools"));
  assert.deepEqual(page.requests, ["/api/session", "/api/repos"]);
});

test("sorts by open fixes and last review with name ties and unreviewed repositories last", async () => {
  const page = await dashboard();
  page.sort.value = "open";
  page.sort.trigger("change");
  assert.deepEqual(page.rows(), repoLinks("Alpha/Tools", "Beta/Tools", "Alpha/Core", "Beta/Lib", "Alpha/Notes"));

  page.sort.value = "recent";
  page.sort.trigger("change");
  assert.deepEqual(page.rows(), repoLinks("Alpha/Core", "Beta/Lib", "Alpha/Tools", "Alpha/Notes", "Beta/Tools"));
});

test("restores search and sort from the URL and resets both from no matches", async () => {
  const first = await dashboard({url:"https://example.test/dashboard?other=yes#list"});
  first.search.value = "alpha";
  first.search.trigger("input");
  first.sort.value = "open";
  first.sort.trigger("change");
  const returned = await dashboard({url:first.url});
  assert.equal(returned.search.value, "alpha");
  assert.equal(returned.sort.value, "open");
  assert.deepEqual(returned.rows(), repoLinks("Alpha/Tools", "Alpha/Core", "Alpha/Notes"));

  returned.search.value = "missing";
  returned.search.trigger("input");
  assert.equal(returned.feedback.textContent, "0 of 5 repositories");
  const [empty] = returned.list.children;
  assert.match(empty.textContent, /No matching repositories/);
  empty.children.find(child => child.tag === "button").trigger("click");
  assert.equal(returned.search.value, "");
  assert.equal(returned.search.focused, true);
  assert.equal(returned.sort.value, "name");
  assert.equal(returned.rows().length, 5);
  assert.equal(returned.url, "https://example.test/dashboard?other=yes#list");
});

test("falls back to name for an unknown sort and preserves the installation empty state", async () => {
  const url = "https://example.test/dashboard?sort=unknown";
  const page = await dashboard({url});
  assert.equal(page.sort.value, "name");
  assert.equal(page.rows()[0], "/dashboard/Alpha/Core");

  const empty = await dashboard({installed:[], url});
  assert.match(empty.toolbar.textContent, /No repositories yet/);
  assert.match(empty.toolbar.textContent, /Install Kodeks/);
  assert.equal(empty.search, undefined);
});
