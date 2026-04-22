"""模板插件 — 违规消息监控与禁言撤回（支持多群、多用户、多词图拦截 + 频率控制 + 动态拉黑 + 对比日志完全开启）。"""

import io
import aiohttp
from PIL import Image
import imagehash
from pathlib import Path  
import re
import time 

from ncatbot.plugin import NcatBotPlugin
from ncatbot.core import registrar
from ncatbot.event.qq import GroupMessageEvent
from ncatbot.app import BotClient
from ncatbot.utils import get_log

LOG = get_log("stopEH_plugin")
bot = BotClient()

# 【核心修复】：全局伪装请求头，彻底解决 403 拦截导致的“假死”跳过问题
REQUEST_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Accept": "image/avif,image/webp,image/apng,image/svg+xml,image/*,*/*;q=0.8"
}

# ================= 配置区 =================
TARGET_GROUPS = [
    "1017571519",
]
TARGET_USERS = [
    "1329893537", 
    "2061972841",
    "2745811259"
]

TARGET_WORDS = [
    "测试禁言"
]  

CURRENT_DIR = Path(__file__).parent

TARGET_IMAGE_PATHS = [
    str(CURRENT_DIR / "badimg.jpg"),
    str(CURRENT_DIR / "badimg2.png"),
    str(CURRENT_DIR / "badimg3.png"),
    str(CURRENT_DIR / "badimg4.png"),
    str(CURRENT_DIR / "badimg5.png"),
] 

HASH_THRESHOLD = 16     
BAN_DURATION = 20      

# 频率控制配置 (防刷屏)
SPAM_LIMIT = 5         
SPAM_WINDOW = 5      
SPAM_BAN_DURATION = 10 

# 连续发送相同图片动态拉黑配置
AUTO_BAN_IMAGE_LIMIT = 3   
# ==========================================

class stopEHPlugin(NcatBotPlugin):
    name = "stopEH_plugin"
    version = "1.5.2" 

    async def on_load(self):
        self.target_hashes = []
        self.user_message_records = {} 
        self.user_last_image = {} 
        
        # ================== 永久记忆加载逻辑 ==================
        all_image_paths = list(TARGET_IMAGE_PATHS)
        
        auto_saved_images = list(CURRENT_DIR.glob("badimg_auto_*.png"))
        if auto_saved_images:
            LOG.info(f"[图库加载] 🔍 扫描到 {len(auto_saved_images)} 张历史动态拉黑图片，正在自动导入...")
            for auto_img in auto_saved_images:
                all_image_paths.append(str(auto_img))
                
        all_image_paths = list(set(all_image_paths))
        # ==============================================================

        for path in all_image_paths:
            try:
                target_img = Image.open(path)
                img_hash = imagehash.phash(target_img)
                self.target_hashes.append((path, img_hash))
                LOG.info(f"[图库加载] ✅ 成功加载目标图片指纹: {Path(path).name} -> {img_hash}")
            except Exception as e:
                LOG.error(f"[图库加载] ❌ 图片加载失败，请检查 {Path(path).name} 是否存在！报错: {e}")
                
        LOG.info(f"{self.name} v{self.version} 已加载，监控功能就绪！(共加载 {len(self.target_hashes)} 张特征图)")

    async def on_close(self):
        LOG.info(f"{self.name} 已卸载")

    async def get_image_hash(self, url: str):
        try:
            async with aiohttp.ClientSession() as session:
                # 带上 headers 进行请求
                async with session.get(url, headers=REQUEST_HEADERS, timeout=10) as response:
                    if response.status == 200:
                        img_bytes = await response.read()
                        img = Image.open(io.BytesIO(img_bytes))
                        return imagehash.phash(img)
                    else:
                        # 如果不是 200，绝不沉默，把腾讯的拦截码打出来！
                        LOG.error(f"[调试] ❌ 图片下载被服务器拒绝，HTTP 状态码: {response.status}")
        except Exception as e:
            LOG.error(f"[调试] ❌ 下载群图片失败: {e}")
        return None

    async def save_bad_image_to_disk(self, url: str, path: Path):
        try:
            async with aiohttp.ClientSession() as session:
                # 同样带上 headers
                async with session.get(url, headers=REQUEST_HEADERS, timeout=10) as response:
                    if response.status == 200:
                        img_bytes = await response.read()
                        with open(path, "wb") as f:
                            f.write(img_bytes)
                    else:
                        LOG.error(f"[调试] ❌ 自动保存黑名单时被拒绝，状态码: {response.status}")
        except Exception as e:
            LOG.error(f"[调试] ❌ 自动保存黑名单图片到本地失败: {e}")

    @registrar.qq.on_group_message()
    async def check_and_ban(self, event: GroupMessageEvent):
        # 开启消息接收日志
        LOG.info(f"[调试] 收到群 {event.group_id} 成员 {event.user_id} 消息: {event.raw_message}")

        if str(event.group_id) in TARGET_GROUPS:
            if TARGET_USERS and str(event.user_id) not in TARGET_USERS:
                LOG.info("[调试] -> 该用户不在特别监控名单中，放行。")
                return

            LOG.info("[调试] -> 群号(及目标成员)匹配成功，开始检测违规内容...")
            
            user_id_str = str(event.user_id)
            current_time = time.time()
            
            # ================== 发言频率控制 ==================
            if user_id_str not in self.user_message_records:
                self.user_message_records[user_id_str] = []
                
            self.user_message_records[user_id_str] = [
                ts for ts in self.user_message_records[user_id_str] 
                if current_time - ts <= SPAM_WINDOW
            ]
            
            self.user_message_records[user_id_str].append(current_time)
            
            if len(self.user_message_records[user_id_str]) > SPAM_LIMIT:
                LOG.info(f"[调试] -> 🚨 触发警告：用户 {user_id_str} 发言过于频繁 ({SPAM_LIMIT}次/{SPAM_WINDOW}秒)！")
                try:
                    await self.api.qq.messaging.delete_msg(message_id=event.message_id)
                    await self.api.qq.manage.set_group_ban(
                        group_id=event.group_id, 
                        user_id=event.user_id,
                        duration=SPAM_BAN_DURATION
                    )
                    LOG.info(f"[调试] -> ✅ 刷屏制裁成功 (禁言 {SPAM_BAN_DURATION} 秒)")
                except Exception as e:
                    LOG.error(f"[调试] -> ❌ 执行刷屏制裁失败！报错信息：{e}")
                
                return
            # ==========================================================

            trigger_flag = False  
            trigger_reason = ""   

            # 2. 检测文本违规
            for word in TARGET_WORDS:
                if word in event.raw_message:
                    trigger_flag = True
                    trigger_reason = f"文本命中关键词 '{word}'"
                    LOG.info(f"[调试] -> 🎯 触发警告：文本检测命中关键词 '{word}'")
                    break 
            
            # 3. 检测图片违规
            if not trigger_flag and "[CQ:image" in event.raw_message:
                LOG.info("[调试] -> 发现包含图片的 CQ 码，开始使用正则提取 URL...")
                urls = re.findall(r"url=(https?://[^,\]]+)", event.raw_message)
                
                for raw_url in urls:
                    img_url = raw_url.replace("&amp;", "&")
                    
                    if img_url:
                        LOG.info(f"[调试] -> 成功提取图片 URL: {img_url[:80]}...")
                        LOG.info("[调试] -> 正在请求腾讯服务器下载该图片...")
                        
                        recv_hash = await self.get_image_hash(img_url)
                        
                        if recv_hash:
                            LOG.info(f"[调试] -> 下载计算完成！提取到当前图片哈希: {recv_hash}")
                            
                            # ================== 动态连续图片拉黑判定 ==================
                            if user_id_str not in self.user_last_image:
                                self.user_last_image[user_id_str] = {"hash": recv_hash, "count": 1}
                            else:
                                last_record = self.user_last_image[user_id_str]
                                if last_record["hash"] is not None and (recv_hash - last_record["hash"]) <= 2:
                                    last_record["count"] += 1
                                    LOG.info(f"[调试] -> ⚠️ 连续发送相同图片警报: 当前连续 {last_record['count']} 次")
                                else:
                                    last_record["hash"] = recv_hash
                                    last_record["count"] = 1
                            
                            if self.user_last_image[user_id_str]["count"] >= AUTO_BAN_IMAGE_LIMIT:
                                trigger_flag = True
                                trigger_reason = f"连续发送同一图片 {AUTO_BAN_IMAGE_LIMIT} 次，触发动态拉黑机制"
                                
                                auto_file_name = f"badimg_auto_{int(time.time())}.png"
                                auto_file_path = CURRENT_DIR / auto_file_name
                                await self.save_bad_image_to_disk(img_url, auto_file_path)
                                
                                self.target_hashes.append((str(auto_file_path), recv_hash))
                                LOG.info(f"[调试] -> 🚨 自动收录完成！已存为 {auto_file_name} 并加入动态黑名单。")
                                
                                self.user_last_image[user_id_str]["count"] = 0
                                break
                            # =================================================================
                            
                            if self.target_hashes:
                                LOG.info("[调试] -> 开始与本地图库进行哈希比对...")
                                for target_path, target_hash in self.target_hashes:
                                    difference = recv_hash - target_hash
                                    img_name = Path(target_path).name 
                                    
                                    # 开启比对结果输出日志
                                    LOG.info(f"[调试] -> 正在比对库中图 [{img_name}] (哈希: {target_hash}) | 差异度 = {difference} (触发阈值: {HASH_THRESHOLD})")
                                    
                                    if difference <= HASH_THRESHOLD:
                                        trigger_flag = True
                                        trigger_reason = f"图片相似度命中 (匹配到库中 {img_name}, 差异度 {difference})"
                                        LOG.info(f"[调试] -> 🎯 触发警告：图片差异度达标，认定为违规图片！")
                                        
                                        self.user_last_image[user_id_str]["count"] = 0
                                        break 
                                        
                        if trigger_flag:
                            break

            # 4. 执行制裁
            if trigger_flag:
                LOG.info(f"[调试] -> 🚨 准备执行制裁！原因：{trigger_reason}")
                try:
                    await self.api.qq.messaging.delete_msg(message_id=event.message_id)
                    LOG.info("[调试] -> ✅ 撤回 API 调用成功")
                    
                    await self.api.qq.manage.set_group_ban(
                        group_id=event.group_id, 
                        user_id=event.user_id,
                        duration=BAN_DURATION
                    )
                    LOG.info(f"[调试] -> ✅ 禁言 API 调用成功 (时长: {BAN_DURATION} 秒)")
                    
                except Exception as e:
                    LOG.error(f"[调试] -> ❌ 执行禁言/撤回失败！底层报错信息：{e}")
            else:
                LOG.info("[调试] -> 检测完毕，该消息安全无违规。")