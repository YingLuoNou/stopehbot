from ncatbot.app import BotClient
from ncatbot.core import registrar
from ncatbot.event.qq import GroupMessageEvent, PrivateMessageEvent

bot = BotClient()

@registrar.on_group_command("hello", ignore_case=True)
async def on_hello(event: GroupMessageEvent):
    await event.reply(text="Hello, NcatBot!")

@registrar.on_private_command("ping")
async def on_ping(event: PrivateMessageEvent):
    await event.reply(text="pong!")

if __name__ == "__main__":
    bot.run()