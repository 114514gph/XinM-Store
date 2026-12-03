# XinM-Store

XinM 应用商店客户端。当前是**可运行的主机参考实现**，负责目录读取、`.xmpkg` 验签、安装、升级、卸载；后续 Plasma GUI 复用同一套原语。

## 已实现

```bash
python3 xinm_store.py catalog
python3 xinm_store.py install org.example.app
python3 xinm_store.py install --package ./app.xmpkg
python3 xinm_store.py verify ./app.xmpkg
python3 xinm_store.py list
python3 xinm_store.py update
python3 xinm_store.py remove org.example.app
```

- 目录：默认读 `XinM-Packages` 的 `catalog.json`，也可 `--catalog` 指向本地文件。
- 验签：Ed25519，公钥在 `keys/public.pem`；签名对象是 canonical manifest。
- 校验：逐文件 size + sha256，拒绝包内路径逃逸、未登记 payload。
- 安装：`<prefix>/apps/<id>/<version>/`，`current` 原子切换；默认前缀 `~/.local/share/xinm`。
- 桌面项：写 `<prefix>/applications/<id>.desktop`，`Exec` 直接指向版本目录，不经过 shell。
- 卸载：默认保留用户数据；`--all` 才删整个应用目录。

## 边界

- 当前只做**整包更新**；`xmpkg.py diff` 已能算文件/块级差异，客户端还没接分块下载。
- 还没有 Plasma GUI；这是给 GUI 和 CI 用的参考客户端。
- 没有系统级安装权限模型；`/opt/xinm` 需要后续接 polkit/权限代理。
- 只接受自包含包；不执行包内脚本，不联网补系统库。

## 许可

MIT。样例包由 `XinM-Packages` 的 `format-v1` Release 提供。
