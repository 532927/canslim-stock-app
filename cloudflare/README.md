# Cloudflare Worker 行情中转（个人自用）

此 Worker 只允许访问代码中列出的腾讯财经、东方财富和同花顺行情域名，不是通用网址代理。

## 部署

1. 登录 Cloudflare 控制台，进入 **Workers & Pages**。
2. 选择 **Create** → **Create Worker**。
3. 给 Worker 起一个名称，例如 `canslim-market-relay`。
4. 将本目录的 `worker.js` 全部内容粘贴到在线编辑器，替换默认代码。
5. 点击 **Deploy**。
6. 复制部署后显示的 Worker URL（形如 `https://你的名称.你的子域.workers.dev`），先不要公开分享。

## 测试

将下面地址中的 Worker URL 替换为你自己的地址后，在浏览器打开：

```
https://你的-worker地址/?url=https%3A%2F%2Fqt.gtimg.cn%2Fq%3Dsh000001
```

如果返回以 `v_sh000001=` 开头的行情文本，说明 Worker 能成功访问腾讯实时行情接口。

## 说明

- 实时行情缓存约 10 秒，搜索缓存约 60 秒，历史 K 线缓存约 1 小时。
- 只接受 HTTPS，且目标域名必须在 Worker 的白名单中。
- Worker 只解决浏览器跨域和公共代理依赖问题；上游行情源或 Cloudflare 网络不可用时，仍可能失败。
- Cloudflare 免费计划有使用额度和限制，实际以 Cloudflare 当前规则为准。
- 不要在公开仓库中放置任何账号密钥或 API Token。
