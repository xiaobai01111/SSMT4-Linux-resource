"""从各渠道官方启动器生成首装目标；不取游戏本体或预下载索引。"""

import tomllib

from .. import catalog
from ..main_routine import game_path
from .launcher import launcher_release


def deliver(_stage, _sources, channels):
    # 每个渠道只有单个安装包；setup 为下载介质，entry 为向导部署的程序。
    targets = []
    for channel, release in channels.items():
        media = release.formal
        targets.append(catalog.InstallRelease(channel, "", media["version"], media["entry"],
                                              [media["asset"]], media["install"]))
    return targets, ()


def publish(config, output, _cache):
    # 取与安装目录相对的同一条声明，避免脚本另存一个主程序名。
    entry = game_path(tomllib.loads(config.read_text(encoding="utf-8"))["main_routine"]["src"])

    def load_channel(source):
        return catalog.Channel({}, launcher_release(source["launcher_installer_url"], entry))

    # 所有渠道都完成验证后，通用发布器才会交付整个候选。
    catalog.publish(config, output, (load_channel, deliver))
