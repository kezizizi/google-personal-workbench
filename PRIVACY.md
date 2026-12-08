# 隐私权政策 / Privacy Policy

个人工作台（Personal Workbench，以下简称“本应用”）是一个在**你自己电脑上**运行的桌面工具，用于把日常事务整理成卡片、提醒和日程。本页说明它如何使用你的 Google 账号数据。

最后更新：2026-12-04

## 一、本应用会访问哪些数据

只有在你本人授权后，本应用才会通过 Google 官方接口访问以下三类数据：

| 数据类型 | 用途 | 权限范围 |
| --- | --- | --- |
| Google 日历 | 读取你的事件，并把你确认过的待办写回日历 | 读写 |
| Google Tasks | 读取任务清单，并写入带四段结构（背景、目标、进展、卡点）的备注 | 读写 |
| Google Drive | 在你自己的云盘里建立 `Personal_Workbench` 文件夹，用于保存工作台数据文件和卡片附件 | 读写 |

本应用不会访问 Gmail、联系人或任何未在上面列出的 Google 数据。

## 二、数据存在哪里

分两处，都由你掌控：

**1. 本机磁盘（主要存放位置）**

工作台的全部数据、配置和你关联的本地文件，都保存在你自己的电脑上，路径由你自行决定。

**2. 你自己的 Google Drive（可关闭）**

当“云盘同步”打开时，本应用会在**你的** Google Drive 里建立一个名为 `Personal_Workbench` 的文件夹，用来存放：

- `01_state/`：工作台的项目状态文件（事务卡片、进展记录等）；
- `06_attachments/`：卡片的附件副本，只有在你另外打开“附件上传”开关时才会上传。

微信聊天原文归档默认仅保存在本机。只有你在「设置 → 消息来源」中明确开启原文上传并配置 Drive 目录后，应用才会将普通会话的 Markdown 归档上传至该目录。归档可能包含未脱敏的会话名称、发送者、发送时间和消息正文。设为「仅归档」的会话仍保存在本机。

这些文件存放于你自己的 Google 账号空间，归你所有。你可以在设置里关掉云盘同步，届时本应用不再向 Drive 写入任何内容，只在本地保存。

Google 返回的访问凭据（令牌）只保存在你本机的配置文件中，不会被发送到除 Google 之外的任何地方。

## 三、开发者能拿到你的数据吗

不能。本应用的开发者没有部署任何后端服务，也没有任何接收数据的接口，因此无法读取你本机的数据，同样无法读取你 Google Drive 里的文件。

需要如实说明的是：启用云盘同步时，数据会存在 Google 的服务器上——那是你自己的账号空间，Google 作为平台方按其自身的服务条款处理这些数据，这不经过开发者。

## 四、数据共享与出售

本应用不向任何第三方共享、转让或出售你的数据，也不用于广告、画像或任何与上述用途无关的分析。

## 五、你的控制权

- 在本应用设置里关闭“云盘同步”，数据就只留在本机；
- 你随时可以在 Google 账号的“第三方应用和服务”页面撤销对本应用的授权；
- 撤销后本应用立即失去访问能力；本机数据和 `Personal_Workbench` 云盘文件夹都仍归你所有，可自行删除；
- 直接删除本机上的工作台数据目录，即可清除全部本地内容。

## 六、联系方式

如对本政策有疑问，请通过 GitHub Issues 联系：

<https://github.com/kezizizi/google-personal-workbench/issues>

## English summary

Personal Workbench is a desktop tool that runs on your own computer. With your explicit consent it reads and writes your Google Calendar, Google Tasks, and files in your own Google Drive, solely to provide those features.

Data lives in two places: on your local disk, and — only when you turn on Drive sync — in a `Personal_Workbench` folder inside your own Google Drive account (state files, plus card attachment copies if you also enable attachment upload). You can disable Drive sync at any time so that nothing is written to Drive.

WeChat archives are stored locally by default. If you enable original-message uploads in Message Sources and configure a Drive folder, Markdown archives of ordinary conversations can be uploaded to that folder. These archives may include conversation names, senders, timestamps, and unredacted message text. Archive-only conversations stay on your computer.

There is no developer backend service: the developer cannot access your local data or your Drive files. Data is never shared, sold, or used for advertising. You can revoke access at any time from your Google Account permissions page. Contact: open an issue at <https://github.com/kezizizi/google-personal-workbench/issues>.
