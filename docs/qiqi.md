# 天气战士 · 七七与 QWeb

在机器人使用的 Python 环境中安装 `qiqi` 分支。

```bash
pip install "nonebot-plugin-weather-fighter[qiqi] @ git+https://github.com/LoCCai/nonebot-plugin-weather-fighter.git@qiqi"
```

将 `nonebot_plugin_weather_fighter` 加入宿主 `[tool.nonebot].plugins`。使用 QQ 官机时，由宿主注册 QQ 适配器，群聊和私聊均通过收到的消息事件回复。仅使用 OneBot v11 的环境可以省略安装命令里的 `[qiqi]`。

七七同时运行其他天气或行情插件时，建议在宿主 `.env` 设置以下配置。

```dotenv
WEATHER_FIGHTER_LEGACY_COMMANDS=false
WEATHER_FIGHTER_QWEB_ENABLED=true
```

| 群聊和私聊命令 | 功能 |
| --- | --- |
| `/天气战士` | PicMenu Next 菜单或文字帮助 |
| `/天气战士行情 河北` | 气温 K 线、天气和本会话的模拟账户 |
| `/天气战士买入 河北 1000` | 按当前温度做多 |
| `/天气战士卖出 河北 1000` | 按当前温度做空。省略金额则平仓。 |
| `/天气战士到价 河北 -2.5 买入 1000` | 到价开仓。将动作换成 `平` 可挂到价平仓单。 |
| `/天气战士平仓 河北` | 平掉该省持仓。省略省份则平掉本会话的全部持仓。 |
| `/天气战士撤单` | 撤销本会话内自己的到价单 |
| `/天气战士倍数 5` | 空仓且没有到价单时设置倍数 |

行情使用省级代表城市的气温。输入市名会定位到该市所属省份，例如输入深圳会定位到广东盘。QQ 图片发送或图表渲染失败时，机器人回复文字行情和天气。

## 七七官机宿主入口

宿主已经用同一个 App 核验 QQ 和群号时，可以直接调用原业务，不需要重造游戏逻辑：

```python
from nonebot_plugin_weather_fighter.matcher import run_bound_command

text, png = await run_bound_command("行情", "河北", user_id="123456", group_id="789012")
```

`name` 与聊天指令同名，包括 `帮助` / `菜单帮助`、`行情` / `天气` / `大盘` / `K线`、`买入`、`卖出`、`平仓`、`到价` / `挂单`、`撤单`、`倍数` / `杠杆` / `倍率`，也可以带 `天气战士` 前缀。`argument` 保持原参数语法：卖出不带金额即平仓，支持 `杠杆 5`、`倍数 5`、到价单等。返回 `(原文字, 可选原图)`，只有行情会带 PNG；宿主发送图片失败时改用原文字。

`user_id` 和 `group_id` 必须是已核验的纯数字 QQ / 群号；OpenID 一类非数字值会抛 `ValueError`，避免错误官机 OpenID 进入。账户键与 OneBot 一致，因此同一 QQ 私聊、群聊和网页共用原模拟盘账户。QQ 官机原始事件由七七交由此入口处理，不再重复投递普通 matcher。

## QWeb 气温模拟盘

FastAPI 宿主提供 `src.qi_web.dependencies` 时，插件挂载 `/qweb/weather-fighter/` 与 `/qweb/api/v1/plugins/weather-fighter/`。内嵌地址为 `/qweb/weather-fighter/embed`。已绑定 QQ 的 QWeb 会员可以查看 K 线与未来一小时天气、对照两个省份、模拟开平仓、挂撤单、改倍数，以及查看和导出个人成交。网页写入使用宿主会话的 CSRF 校验。

网页默认打开与私聊共用的个人模拟账户。在「模拟账户」选择已加入的群，可查看和操作自己在该群的模拟盘，也可以导出该盘的成交。网页通过七七宿主逐次核验当前成员身份及对应群指令的权限。七七官机使用已核验的 QQ 与群号访问同一群盘。

QWeb 聊天可发现 `nonebot_plugin_weather_fighter.qiqi_chat` 中的 `weather_fighter_forecast`。已加载的 MoEllmChats 也可注册该天气查询工具。

SQLite 沿用 `nonebot_plugin_localstore` 下的 `game.db`。升级时会为成交记录增加操作类型，新流水显示开仓、平仓、到价成交或强平，原有流水显示为历史成交。
