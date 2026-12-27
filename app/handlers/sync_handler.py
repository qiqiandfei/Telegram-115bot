# -*- coding: utf-8 -*-

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import ContextTypes, CommandHandler, ConversationHandler, CallbackQueryHandler
import init
from warnings import filterwarnings
from telegram.warnings import PTBUserWarning
from app.web.services.strm_sync import start_sync_job

filterwarnings(action="ignore", message=r".*CallbackQueryHandler", category=PTBUserWarning)


SELECT_MAIN_CATEGORY_SYNC, SELECT_SUB_CATEGORY_SYNC = range(30, 32)


async def sync_strm_files(update: Update, context: ContextTypes.DEFAULT_TYPE):
    usr_id = update.message.from_user.id
    if not init.check_user(usr_id):
        await update.message.reply_text("⚠️ 对不起，您无权使用115机器人！")
        return ConversationHandler.END

    # 显示主分类（电影/剧集）
    keyboard = [
        [InlineKeyboardButton(f"📁 {category['display_name']}", callback_data=category['name'])] for category in
        init.bot_config['category_folder']
    ]
    # 添加退出按钮
    keyboard.append([InlineKeyboardButton("退出", callback_data="quit")])
    reply_markup = InlineKeyboardMarkup(keyboard)
    await context.bot.send_message(chat_id=update.effective_chat.id, text="❓请选择要同步的分类：",
                                   reply_markup=reply_markup)
    return SELECT_MAIN_CATEGORY_SYNC


async def select_main_category_sync(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if not init.check_user(query.from_user.id):
        await query.answer("无权执行此操作", show_alert=True)
        return ConversationHandler.END
    await query.answer()

    selected_main_category = query.data
    if selected_main_category == "return":
        # 显示主分类
        keyboard = [
            [InlineKeyboardButton(f"📁 {category['display_name']}", callback_data=category['name'])]
            for category in init.bot_config['category_folder']
        ]
        keyboard.append([InlineKeyboardButton("退出", callback_data="quit")])
        reply_markup = InlineKeyboardMarkup(keyboard)
        await context.bot.send_message(chat_id=update.effective_chat.id,
                                       text="❓请选择要同步的分类：",
                                       reply_markup=reply_markup)
        return SELECT_MAIN_CATEGORY_SYNC
    elif selected_main_category == "quit":
        # 直接退出会话
        return await quit_conversation(update, context)
    else:
        context.user_data["selected_main_category"] = selected_main_category
        sub_categories = [
            item['path_map'] for item in init.bot_config["category_folder"] if item['name'] == selected_main_category
        ][0]

        # 创建子分类按钮
        keyboard = [
            [InlineKeyboardButton(f"📁 {category['name']}", callback_data=category['path'])] for category in sub_categories
        ]
        keyboard.append([InlineKeyboardButton("退出", callback_data="quit")])
        reply_markup = InlineKeyboardMarkup(keyboard)
        await query.edit_message_text("❓请选择要同步的目录：", reply_markup=reply_markup)
        return SELECT_SUB_CATEGORY_SYNC
    

async def select_sub_category_sync(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if not init.check_user(query.from_user.id):
        await query.answer("无权执行此操作", show_alert=True)
        return ConversationHandler.END
    await query.answer()
    # 获取用户选择的路径 "/影视/电影/外语电影/"
    selected_path = query.data
    if selected_path == "quit":
        return await quit_conversation(update, context)
    init.logger.debug(f"selected_path: {selected_path}")
    try:
        if init.bot_config.get("strm_mode", "disable") == "disable":
            await query.edit_message_text(text="⚠️ 当前strm同步功能已禁用！")
            return ConversationHandler.END
        job = start_sync_job(
            str(update.effective_user.id),
            selected_path,
            "incremental",
            source="telegram",
        )
        await query.edit_message_text(
            text=(
                f"🔄 [{selected_path}] 已加入后台同步队列。\n"
                f"任务：{job['id'][:8]}\n"
                "同步完成后会自动通知，扫描期间请勿重复发起。"
            )
        )
        return ConversationHandler.END
    except (RuntimeError, ValueError) as e:
        await query.edit_message_text(text=f"❌ 同步strm文件失败：{str(e)}！")
        return ConversationHandler.END
    

async def quit_conversation(update: Update, context: ContextTypes.DEFAULT_TYPE):
    # 检查是否是回调查询
    if update.callback_query:
        await update.callback_query.edit_message_text(text="🚪用户退出本次会话")
    else:
        await context.bot.send_message(chat_id=update.effective_chat.id, text="🚪用户退出本次会话")
    return ConversationHandler.END

def register_sync_handlers(application):
    # 同步strm软链
    sync_handler = ConversationHandler(
        entry_points=[CommandHandler("sync", sync_strm_files)],
        states={
            SELECT_MAIN_CATEGORY_SYNC: [CallbackQueryHandler(select_main_category_sync)],
            SELECT_SUB_CATEGORY_SYNC: [CallbackQueryHandler(select_sub_category_sync)],
        },
        fallbacks=[CommandHandler("q", quit_conversation)],
        per_chat=True
    )
    application.add_handler(sync_handler)
    init.logger.info("✅ Sync处理器已注册")