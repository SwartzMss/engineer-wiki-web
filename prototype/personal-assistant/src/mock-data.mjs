export const DEMO_NOTICE =
  "演示数据：以下内容为原型内置的模拟资料，不对应任何真实仓库、个人或变更记录。";

export const demoProfile = {
  displayName: "林舟（演示）",
  headline: "后端工程师 · C++ / Rust",
  summary:
    "关注高并发服务、设备侧通信与跨平台构建，习惯用可复现的测试和 changelog 说明改动。以上为原型内置的公开资料示例。",
  focusAreas: [
    "C++17 / C++20 服务端开发",
    "Rust 异步服务与 FFI",
    "性能分析与压测",
    "跨平台构建与 CI",
  ],
  publicNote:
    "公开范围只包含这份简介、擅长方向与演示联系方式；仓库名称、代码和变更记录不对访客开放。",
  contact: {
    email: "demo@example.com",
    note: "演示邮箱，不会真实收信",
  },
};

export const demoRepo = {
  id: "demo-org/demo-service",
  owner: "demo-org",
  name: "demo-service",
  displayName: "demo-service（演示试点仓库）",
  visibility: "private",
  defaultBranch: "main",
  lastSyncedAt: "2026-12-12T10:20:00Z",
  readme: {
    version: "v2.4.0",
    url: "https://github.com/demo-org/demo-service/blob/main/README.md",
    excerpt:
      "demo-service 是演示用的服务端组件：C++ 处理请求，Rust 客户端通过 FFI 调用。约定 main 为默认分支，发布走 tag + Release，变更必须写入 CHANGELOG。",
  },
  changelogUrl: "https://github.com/demo-org/demo-service/blob/main/CHANGELOG.md",
  changelog: [
    {
      version: "v2.4.0",
      date: "2026-12-11",
      sha: "a1b2c3d",
      url: "https://github.com/demo-org/demo-service/releases/tag/v2.4.0",
      items: [
        "新增 Rust 客户端取消请求的示例",
        "修复 Windows 下构建脚本对路径空格的解析",
      ],
    },
    {
      version: "v2.3.1",
      date: "2026-12-03",
      sha: "7c6b5a4",
      url: "https://github.com/demo-org/demo-service/releases/tag/v2.3.1",
      items: ["修复高并发下连接回收不及时的问题"],
    },
  ],
  releases: [
    {
      tag: "v2.4.0",
      publishedAt: "2026-12-11",
      url: "https://github.com/demo-org/demo-service/releases/tag/v2.4.0",
      summary: "支持请求取消示例，修复 Windows 构建脚本。",
    },
  ],
  mergedPRs: [
    {
      number: 172,
      title: "feat: 支持 Rust 客户端取消语义",
      mergedAt: "2026-12-10",
      sha: "9f8e7d6",
      url: "https://github.com/demo-org/demo-service/pull/172",
    },
    {
      number: 170,
      title: "fix: Windows 构建脚本处理路径空格",
      mergedAt: "2026-12-09",
      sha: "5d4c3b2",
      url: "https://github.com/demo-org/demo-service/pull/170",
    },
  ],
  commits: [
    {
      sha: "a1b2c3d",
      message: "chore(release): v2.4.0",
      date: "2026-12-11",
      url: "https://github.com/demo-org/demo-service/commit/a1b2c3d",
    },
  ],
  members: [
    { login: "wangmin", displayName: "王敏", permission: "admin" },
    { login: "chenxi", displayName: "陈曦", permission: "read" },
  ],
};

export const demoPersonas = [
  { key: "visitor", label: "访客（未登录）", kind: "visitor" },
  {
    key: "wangmin",
    label: "成员 · 王敏（管理员）",
    kind: "member",
    login: "wangmin",
    displayName: "王敏",
  },
  {
    key: "lijiang",
    label: "成员 · 李强（无权限）",
    kind: "member",
    login: "lijiang",
    displayName: "李强",
  },
];
