# Alfonso Frontend (Vue 3)

## Develop

```bash
# 仓库根目录（绑定 0.0.0.0 以便局域网访问后端）
.venv\Scripts\python.exe manage.py runserver 0.0.0.0:8000

# frontend
cd frontend
npm install
npm run dev
```

本机打开 http://127.0.0.1:5173  

同局域网其它设备：用电脑的局域网 IP，例如 `http://192.168.x.x:5173`（`npm run dev` 启动时终端会打印 Network 地址）。API 经 Vite 代理到本机 Django，手机/平板一般只需开 5173。

若打不开：检查 Windows 防火墙是否放行 5173（以及直连后端时的 8000）。

- 登录页：任意用户名 + 密码（本地会话）
- 左侧：当前平台功能模块（TikTok / Shein / Temu 隔离）
- 顶栏：访问标签（不重复）| 平台切换 | 头像个人中心
