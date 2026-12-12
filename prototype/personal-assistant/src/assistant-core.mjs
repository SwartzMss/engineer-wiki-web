import { DEMO_NOTICE, demoProfile, demoRepo } from "./mock-data.mjs";

const PROFILE_KEYWORDS = [
  "你是谁",
  "介绍一下",
  "介绍",
  "本人",
  "背景",
  "简历",
  "擅长",
  "会什么",
  "能力",
  "做什么",
];
const CONTACT_KEYWORDS = ["联系", "邮箱", "email", "怎么找", "合作", "约"];
const README_KEYWORDS = ["怎么开始", "快速开始", "上手", "接入", "readme", "开始使用"];
const SECURITY_KEYWORDS = ["安全", "漏洞", "cve", "security"];
const CHANGES_KEYWORDS = [
  "改了什么",
  "最近改",
  "变更",
  "changelog",
  "release",
  "版本",
  "提交",
  "commit",
  "pr",
  "pull request",
  "合并",
  "更新",
];
const REPO_KEYWORDS = [
  "仓库",
  "repo",
  "代码",
  "项目",
  "demo-service",
  ...CHANGES_KEYWORDS,
];

const hasAny = (text, words) => words.some((word) => text.includes(word));

const formatSync = (iso) =>
  iso ? `${iso.slice(0, 16).replace("T", " ")} UTC` : "—";

const PUBLIC_ACCESS = {
  allowed: true,
  code: "public",
  permission: "public",
  scope: "公开资料",
  label: "公开资料访问",
  message: "公开资料：仅包含本人批准公开的简介、擅长方向与联系方式。",
};

const publicSync = {
  lastSyncedAt: null,
  stale: false,
  warning: null,
};

export function getRepoAccess(repo, persona) {
  if (!persona || persona.kind !== "member") {
    return {
      allowed: false,
      code: "visitor",
      permission: "none",
      scope: "仓库访问",
      label: "仓库访问",
      message: "访客只能查看公开资料，仓库内容不对访客开放。",
    };
  }
  const member = repo.members.find((item) => item.login === persona.login);
  if (!member) {
    return {
      allowed: false,
      code: "no_permission",
      permission: "none",
      scope: "仓库访问",
      label: "仓库访问",
      message: `${persona.displayName} 当前不在该仓库的授权成员中，服务端已拒绝访问仓库内容。`,
    };
  }
  return {
    allowed: true,
    code: "allowed",
    permission: member.permission,
    scope: "仓库访问",
    label: "仓库访问",
    message: `已授权（${
      member.permission === "admin" ? "管理员" : "开发者"
    }，问答只读）。`,
  };
}

export function getSyncState(repo, { simulateSyncFailure = false } = {}) {
  if (simulateSyncFailure) {
    return {
      lastSyncedAt: "2026-12-11T08:00:00Z",
      stale: true,
      warning:
        "同步异常（演示）：最近一次同步失败，以下数据可能已过期。请以 GitHub 原始页面为准。",
    };
  }
  return {
    lastSyncedAt: repo.lastSyncedAt,
    stale: false,
    warning: null,
  };
}

function profileAnswer(persona, access) {
  const display = persona.displayName ? `${persona.displayName}，` : "";
  return {
    intent: "profile",
    kind: "profile",
    answer: [
      `${display}这是演示人物的公开简介：`,
      `- ${demoProfile.displayName} · ${demoProfile.headline}`,
      `- ${demoProfile.summary}`,
      `- 擅长方向：${demoProfile.focusAreas.join("、")}`,
      `- ${demoProfile.publicNote}`,
    ].join("\n"),
    citations: [],
    access,
    publicAccess: PUBLIC_ACCESS,
    sync: publicSync,
  };
}

function contactAnswer(access) {
  return {
    intent: "contact",
    kind: "profile",
    answer: [
      `公开联系方式：${demoProfile.contact.email}（${demoProfile.contact.note}）。`,
      "首版访客会话不保存对话记录；如需留言功能，需要负责人先确认用途、可读者与保存期限。",
    ].join("\n"),
    citations: [],
    access,
    publicAccess: PUBLIC_ACCESS,
    sync: publicSync,
  };
}

function refusalAnswer(access, persona) {
  const followUp =
    access.code === "visitor"
      ? "如需了解公开资料（简介、擅长方向、联系方式）可以继续提问。"
      : `如需查询仓库，请让仓库管理员把 ${persona.displayName} 加入试点仓库的授权成员。`;
  return {
    intent: "repo",
    kind: "refusal",
    answer: `${access.message} 本次不会返回任何仓库内容、引用或链接。${followUp}`,
    citations: [],
    access,
    publicAccess: PUBLIC_ACCESS,
    sync: publicSync,
  };
}

function readmeAnswer(repo, access, sync) {
  const lines = [
    `README（版本 ${repo.readme.version}，默认分支 ${repo.defaultBranch}）摘要：`,
    `- ${repo.readme.excerpt}`,
    `- 最近成功同步：${formatSync(sync.lastSyncedAt)}。`,
  ];
  if (sync.warning) lines.unshift(sync.warning);
  return {
    intent: "repo-readme",
    kind: "repo-readme",
    answer: lines.join("\n"),
    citations: [
      {
        title: "README.md",
        url: repo.readme.url,
        kind: "readme",
        ref: repo.readme.version,
      },
    ],
    access,
    publicAccess: PUBLIC_ACCESS,
    sync,
  };
}

function changesAnswer(repo, access, sync) {
  const latest = repo.changelog[0];
  const headCommit = repo.commits[0];
  const prs = repo.mergedPRs.slice(0, 2);
  const lines = [
    "根据试点仓库的 CHANGELOG、Release、默认分支提交与已合并 PR，最近变更为：",
    `- ${latest.version}（${latest.date}）：${latest.items.join("；")}`,
    `- 默认分支 ${repo.defaultBranch} 最近提交 ${headCommit.sha}：${headCommit.message}（${headCommit.date}）`,
    ...prs.map(
      (pr) =>
        `- PR #${pr.number} ${pr.title}（合并于 ${pr.mergedAt}，commit ${pr.sha}）`
    ),
    `- 同步信息：最近成功同步 ${formatSync(sync.lastSyncedAt)}，默认分支 ${repo.defaultBranch}。`,
  ];
  if (sync.warning) lines.unshift(sync.warning);
  return {
    intent: "repo-changes",
    kind: "repo-changes",
    answer: lines.join("\n"),
    citations: [
      {
        title: `Release ${latest.version}`,
        url: latest.url,
        kind: "release",
        ref: latest.version,
      },
      {
        title: "CHANGELOG",
        url: repo.changelogUrl,
        kind: "changelog",
        ref: latest.version,
      },
      {
        title: `提交 ${headCommit.sha}（默认分支 ${repo.defaultBranch}）`,
        url: headCommit.url,
        kind: "commit",
        ref: headCommit.sha,
      },
      ...prs.map((pr) => ({
        title: `PR #${pr.number} ${pr.title}`,
        url: pr.url,
        kind: "pull_request",
        ref: pr.sha,
      })),
    ],
    access,
    publicAccess: PUBLIC_ACCESS,
    sync,
  };
}

function securityInsufficientAnswer(access, sync) {
  return {
    intent: "repo-security",
    kind: "insufficient",
    answer: [
      "证据不足，暂不能回答安全相关变更。",
      "- 现有来源（CHANGELOG、Release、已合并 PR）没有安全标签，也没有 security advisory 数据。",
      "- 缺少：安全公告、安全标签、漏洞编号；补齐来源后再回答。",
    ].join("\n"),
    citations: [],
    access,
    publicAccess: PUBLIC_ACCESS,
    sync,
  };
}

function unknownAnswer(access) {
  return {
    intent: "unknown",
    kind: "unknown",
    answer:
      "我目前只覆盖公开资料（简介、擅长方向、联系方式），以及授权成员对试点仓库 README / CHANGELOG / Release / 已合并 PR 的只读查询。",
    citations: [],
    access,
    publicAccess: PUBLIC_ACCESS,
    sync: publicSync,
  };
}

export function ask({
  question,
  persona,
  repo = demoRepo,
  simulateSyncFailure = false,
}) {
  const text = String(question || "").trim();
  if (!text) return unknownAnswer(getRepoAccess(repo, persona));

  const access = getRepoAccess(repo, persona);
  const sync = getSyncState(repo, { simulateSyncFailure });

  if (hasAny(text, REPO_KEYWORDS)) {
    if (!access.allowed) return refusalAnswer(access, persona);
    if (hasAny(text, SECURITY_KEYWORDS))
      return securityInsufficientAnswer(access, sync);
    if (hasAny(text, README_KEYWORDS)) return readmeAnswer(repo, access, sync);
    return changesAnswer(repo, access, sync);
  }

  if (hasAny(text, CONTACT_KEYWORDS)) return contactAnswer(access);
  if (hasAny(text, PROFILE_KEYWORDS)) return profileAnswer(persona, access);
  return unknownAnswer(access);
}

export { DEMO_NOTICE };

export const demoData = { profile: demoProfile, repo: demoRepo };
