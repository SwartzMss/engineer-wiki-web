import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import { ask } from "./src/assistant-core.mjs";
import { demoPersonas, demoRepo } from "./src/mock-data.mjs";

const persona = (key) => {
  const found = demoPersonas.find((item) => item.key === key);
  assert.ok(found, `缺少演示身份：${key}`);
  return found;
};

const LEAK_TOKENS = [
  "demo-service",
  "demo-org",
  "v2.4.0",
  "9f8e7d6",
  "a1b2c3d",
  "PR #172",
  "pull/172",
];

function assertNoRepoLeak(result, label) {
  const blob = `${result.answer}\n${JSON.stringify(result.citations)}`;
  for (const token of LEAK_TOKENS) {
    assert.ok(
      !blob.includes(token),
      `${label} 泄露仓库内容：${token}`
    );
  }
}

const results = [];
async function check(name, run) {
  try {
    await run();
    results.push({ name, ok: true });
  } catch (error) {
    results.push({ name, ok: false, error: error.message });
  }
}

await check("路径 1 · 访客问答（公开资料）", () => {
  const result = ask({ question: "你是谁？", persona: persona("visitor") });
  assert.equal(result.kind, "profile");
  assert.match(result.answer, /后端工程师/);
  assert.match(result.answer, /C\+\+/);
  assert.equal(result.citations.length, 0);
  assertNoRepoLeak(result, "访客公开资料回答");

  const contact = ask({ question: "怎么联系你？", persona: persona("visitor") });
  assert.match(contact.answer, /demo@example\.com/);
  assertNoRepoLeak(contact, "访客联系方式回答");
});

await check("路径 1b · 访客越权提问被拒绝", () => {
  const result = ask({
    question: "这个仓库最近改了什么？",
    persona: persona("visitor"),
  });
  assert.equal(result.kind, "refusal");
  assert.equal(result.access.code, "visitor");
  assert.equal(result.citations.length, 0);
  assertNoRepoLeak(result, "访客越权回答");
});

await check("路径 2 · 成员查询仓库变更", () => {
  const result = ask({
    question: "最近改了什么？",
    persona: persona("wangmin"),
  });
  assert.equal(result.kind, "repo-changes");
  assert.equal(result.access.allowed, true);
  assert.equal(result.access.permission, "admin");
  assert.match(result.answer, /v2\.4\.0/);
  assert.match(result.answer, /PR #172/);
  assert.match(result.answer, /a1b2c3d/, "变更回答应包含默认分支最近提交 SHA");
  assert.ok(result.citations.length >= 4, "变更回答应包含多条引用");
  const commitCitation = result.citations.find((item) => item.kind === "commit");
  assert.ok(commitCitation, "变更回答应包含默认分支提交引用");
  assert.equal(commitCitation.ref, "a1b2c3d");
  assert.match(commitCitation.url, /^https:\/\/.*\/commit\/a1b2c3d$/);
  for (const citation of result.citations) {
    assert.match(citation.url, /^https:\/\//, "引用必须带原文链接");
    assert.ok(citation.ref, "引用必须带版本或 SHA");
  }
  assert.ok(result.sync.lastSyncedAt, "回答必须带最近成功同步时间");

  const readme = ask({
    question: "怎么开始接入这个仓库？",
    persona: persona("wangmin"),
  });
  assert.equal(readme.kind, "repo-readme");
  assert.equal(readme.citations[0].kind, "readme");
  assert.equal(readme.citations[0].ref, "v2.4.0");
});

await check("路径 2b · 同步异常与证据不足提示", () => {
  const stale = ask({
    question: "最近改了什么？",
    persona: persona("wangmin"),
    simulateSyncFailure: true,
  });
  assert.equal(stale.sync.stale, true);
  assert.match(stale.answer, /可能.*过期/);

  const security = ask({
    question: "有哪些安全相关的变更？",
    persona: persona("wangmin"),
  });
  assert.equal(security.kind, "insufficient");
  assert.match(security.answer, /缺少/);
  assert.equal(security.citations.length, 0);
});

await check("路径 3 · 无权限成员访问被拒绝", () => {
  const result = ask({
    question: "最近改了什么？",
    persona: persona("lijiang"),
  });
  assert.equal(result.kind, "refusal");
  assert.equal(result.access.code, "no_permission");
  assert.equal(result.access.allowed, false);
  assert.equal(result.citations.length, 0);
  assertNoRepoLeak(result, "无权限成员回答");

  const readme = ask({
    question: "这个仓库的 README 说了什么？",
    persona: persona("lijiang"),
  });
  assert.equal(readme.kind, "refusal");
  assert.equal(readme.citations.length, 0);
  assertNoRepoLeak(readme, "无权限成员 README 回答");
});

await check("权限标签 · 公开资料与仓库访问分开", () => {
  const visitor = ask({ question: "你是谁？", persona: persona("visitor") });
  assert.equal(visitor.publicAccess.allowed, true, "公开资料访客可用");
  assert.equal(visitor.access.allowed, false, "访客无仓库访问");
  assert.equal(visitor.access.scope, "仓库访问");

  const member = ask({ question: "最近改了什么？", persona: persona("wangmin") });
  assert.equal(member.publicAccess.allowed, true);
  assert.equal(member.access.allowed, true);
});

await check("无权限时不暴露同步元数据", () => {
  for (const key of ["visitor", "lijiang"]) {
    for (const question of ["最近改了什么？", "你是谁？"]) {
      const result = ask({ question, persona: persona(key) });
      assert.equal(
        result.sync.lastSyncedAt,
        null,
        `${key} 的回答不应带同步时间`
      );
      const blob = JSON.stringify(result);
      assert.ok(
        !blob.includes("2026-12-12T10:20"),
        `${key} 的回答不应泄露仓库同步时间`
      );
      assert.ok(
        !blob.includes("同步正常"),
        `${key} 的回答不应泄露同步状态`
      );
    }
  }
});

await check("界面标注演示数据", async () => {
  const htmlPath = fileURLToPath(new URL("./index.html", import.meta.url));
  const html = await readFile(htmlPath, "utf8");
  assert.match(html, /演示数据/);
  assert.match(html, /DEMO/);
  assert.match(html, /id="demoBanner"/);
});

const failures = results.filter((item) => !item.ok);

for (const item of results) {
  if (item.ok) {
    console.log(`通过 · ${item.name}`);
  } else {
    console.error(`失败 · ${item.name}\n  ${item.error}`);
  }
}

if (failures.length > 0) {
  console.error(`\n${failures.length}/${results.length} 项失败。`);
  process.exit(1);
}

console.log(`\n全部 ${results.length} 项通过。`);

