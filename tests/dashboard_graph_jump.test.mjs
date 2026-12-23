import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import test from "node:test";
import {createContext, runInContext} from "node:vm";

const script = readFileSync(new URL("../templates/dashboard/dashboard.js", import.meta.url), "utf8");

function openDashboard(url) {
  const elements = new Map();
  const requests = [];
  const filters = new URLSearchParams(url.search);
  filters.delete("page");
  filters.delete("cursor");

  function createElement(tag) {
    return {
      tag, children:[], append(...children) {this.children.push(...children);},
      querySelectorAll() {return [];}, setAttribute() {}, addEventListener() {}
    };
  }

  const context = createContext({
    location:url, URLSearchParams, AbortController,
    history:{replaceState() {}}, window:{addEventListener() {}},
    FormData:class {
      [Symbol.iterator]() {return filters.entries();}
    },
    document:{
      createElement,
      querySelector(selector) {
        if (!elements.has(selector)) elements.set(selector, createElement(selector));
        return elements.get(selector);
      }
    },
    fetch(href) {
      requests.push(href);
      return new Promise(() => {});
    }
  });
  runInContext(script, context);
  return {context, elements, requests};
}

test("Python suggestion links encode the exact path and retain review state", () => {
  const url = new URL("https://kodeks.test/dashboard/org/repo?severity=high&status=open&cursor=next%3Aa%2Bb");
  const {context} = openDashboard(url);
  const card = runInContext("suggestion", context);
  const file = "pkg/⛅ &+#%/<module>.py";
  const item = {id:"1", title:"Finding", file_path:file, status:"open", line_start:99};
  const actionIn = article => article.children.find(child => child.className === "actions")
    .children.find(child => child.textContent === "View in graph");

  const action = actionIn(card(item));
  assert(action);
  const graphUrl = new URL(action.href, url);
  assert.equal(graphUrl.searchParams.get("view"), "graph");
  assert.equal(graphUrl.searchParams.get("file"), file);
  assert.equal(graphUrl.searchParams.get("cursor"), "next:a+b");
  assert.equal(actionIn(card({...item, file_path:"README.md"})), undefined);
  assert.equal(actionIn(card({...item, file_path:null})), undefined);

  const {elements, requests} = openDashboard(graphUrl);
  assert.equal(elements.get("#fixes-view").href, url.pathname + url.search);
  const cleared = new URL(elements.get("#graph-view").href, url);
  assert.equal(cleared.searchParams.get("file"), null);
  assert.equal(cleared.searchParams.get("view"), "graph");
  assert.equal(cleared.searchParams.get("severity"), "high");
  assert.equal(cleared.searchParams.get("status"), "open");
  assert.equal(cleared.searchParams.get("cursor"), "next:a+b");
  assert.equal(requests.at(-1), "/api/repos/org/repo/graph");
});

test("a file graph retains numbered pagination when no cursor is present", () => {
  const url = new URL("https://kodeks.test/dashboard/org/repo?severity=low&page=3");
  const {context} = openDashboard(url);
  const card = runInContext("suggestion", context)({id:"1", file_path:"main.py", status:"open"});
  const actions = card.children.find(child => child.className === "actions");
  const graphUrl = new URL(actions.children.find(child => child.textContent === "View in graph").href, url);
  assert.equal(graphUrl.searchParams.get("page"), "3");
  assert.equal(openDashboard(graphUrl).elements.get("#fixes-view").href, url.pathname + url.search);
});
