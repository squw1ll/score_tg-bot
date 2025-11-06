import asyncio
import json
import logging
from datetime import datetime
from typing import Dict, Any, List
import httpx
import os 
from telethon import TelegramClient, types
from telethon.tl import functions
from telethon.tl.functions.channels import GetChannelRecommendationsRequest
from telethon.errors import FloodWaitError, MessageTooLongError


CONFIG_PATH = "config.json"
#################################################################
DEFAULT_CONFIG = {
    "api_id": "",
    "api_hash": "",
    "session_name": "session_recommendations",
    "openrouter_api_key": "",
    "openrouter_model": "gpt-3.5-turbo",
    "keywords": [],
    "posts_per_channel": 5,
    "similar_channels_limit": 10,
    "crawl_depth": 2,
    "max_channels": 10,
    "ai_prompt": """
    Ты аналитик контента. Проанализируй пост и верни ОДИН JSON без пояснений:
    {"quality": число_1-10,  "relevance": число_1-10, "expertise": число_1-10, "usefulness": число_1-10}
    """,
    "output_channel": ""
}


logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")


######################################################################################################
def ask_config_interactively() -> dict:
    print("\n📋 Введите данные для запуска бота:\n")

    api_id = input("Введите ваш api_id: ").strip()
    api_hash = input("Введите ваш api_hash: ").strip()
    openrouter_api_key = input("Введите ваш OpenRouter API Key: ").strip()
    keywords_raw = input("Введите ключевые слова через запятую: ").strip()
    posts_per_channel = input("Сколько постов анализировать с каждого канала? (по умолчанию 6): ").strip()
    max_channels = input("Максимальное количество каналов для анализа (по умолчанию 13): ").strip()
    output_channel = input("Введите username канала для вывода результатов (пример: @my_output_channel): ").strip()





    config = DEFAULT_CONFIG.copy()
    config["api_id"] = int(api_id)
    config["api_hash"] = api_hash
    config["openrouter_api_key"] = openrouter_api_key
    config["keywords"] = [k.strip() for k in keywords_raw.split(",") if k.strip()]
    config["posts_per_channel"] = int(posts_per_channel or 6)
    config["max_channels"] = int(max_channels or 13)
    config["output_channel"] = output_channel




    return config


########################################################################################
def load_or_create_config() -> dict:
    if os.path.exists(CONFIG_PATH):
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            config = json.load(f)
        print(f"\n Конфигурация загружена из {CONFIG_PATH}")
        use_old = input("Использовать сохранённую конфигурацию? (Y/n): ").strip().lower()
        if use_old in ("", "y", "yes"):
            return config
        else:
            print("\n Ввод новой конфигурации...")
            config = ask_config_interactively()
    else:
        config = ask_config_interactively()

    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(config, f, ensure_ascii=False, indent=2)
    print(f"\n💾 Конфигурация сохранена в {CONFIG_PATH}")
    return config

#####################################################################################################################
class ContentAnalyzer:
    def __init__(self, api_key: str, model: str, prompt_template: str, base_url: str = "https://api.openai.com/v1"):
        self.api_key = api_key
        self.model = model
        self.prompt_template = prompt_template
        self.endpoint = f"{base_url.rstrip('/')}/chat/completions"

    async def analyze_single_message(self, text: str, date: str = None) -> Dict[str, Any]:
        truncated = (text or "")[:2000]
        date_info = f"\nДата публикации: {date}" if date else ""

        prompt = f"""
Ты аналитик Telegram-контента в сфере бизнеса, инвестиций и управления капиталом.

Оцени этот пост строго по критериям ниже и выведи **только JSON** без пояснений.

БЛОК A — Оценка канала/контента:
1. **audience_relevance (1–10)** — насколько тема поста соответствует целевой аудитории:
   - 10 = финансы, инвестиции, капитал, управление активами, бизнес-аналитика, владельцы бизнеса;
   - 5 = общие бизнес-темы, предпринимательство;
   - 1 = личностный рост, новости, юмор, нерелевантно.
2. **audience_quality (1–10)** — уровень аудитории:
   - 10 = упоминания “директор”, “владелец”, “инвестор”, “капитал”, “оборотный капитал”, “договор займа”;
   - 5 = общий бизнес-контекст без терминов;
   - 1 = аудитория без финансовой грамотности, микрозаймы, кредиты и т.п.
3. **activity (1–10)** — вовлеченность и активность:
   - 10 = регулярные публикации, дискуссии, вопросы;
   - 5 = периодические посты;
   - 1 = мало активности.

БЛОК B — Сигналы потребности (lead signals):
4. **lead_signal (1–5)**:
   - 5 = прямой запрос инвестиций/финансирования ("ищу займ", "нужны инвестиции", "куда вложить");
   - 4 = описание финансовой проблемы ("высокая ставка", "кассовый разрыв", "надоело", "нестабильность");
   - 3 = демонстрация капитала ("продал долю", "есть свободные средства", "сбережения");
   - 2 = общий бизнес-контент;
   - 1 = не связано с бизнес-сигналами.
5. **legal_interest_bonus (0 или 1)**:
   +1 — если упоминаются юридические или договорные аспекты ("оформить договор", "залог", "поручительство", "безопасность сделки").

Формула:
**total** = среднее(audience_relevance, audience_quality, activity) + (lead_signal − 2) × 0.7 + legal_interest_bonus × 0.3

Ответь строго JSON без пояснений.

Текст:
{truncated}
{date_info}
"""

        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": "Ты эксперт по анализу бизнес-контента. Отвечай строго JSON без текста и форматирования."},
                {"role": "user", "content": prompt}
            ],
            "temperature": 0,
            "max_tokens": 400
        }

        headers = {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}

        async with httpx.AsyncClient(timeout=40.0) as client:
            try:
                resp = await client.post(self.endpoint, headers=headers, json=payload)
            except Exception as e:
                logging.error(f"HTTP ошибка при вызове OpenRouter: {e}")
                return self._default_scores()

            if resp.status_code != 200:
                logging.error(f"OpenRouter HTTP {resp.status_code}: {resp.text}")
                return self._default_scores()

            try:
                data = resp.json()
                content = data["choices"][0]["message"]["content"]
            except Exception:
                logging.warning(f"Не удалось распарсить ответ OpenRouter: {resp.text}")
                return self._default_scores()

            return self._parse_response(content)

    def _default_scores(self):
        return {
            "audience_relevance": 5,
            "audience_quality": 5,
            "activity": 5,
            "lead_signal": 2,
            "legal_interest_bonus": 0,
            "total": 5
        }

    def _parse_response(self, content: str) -> Dict[str, Any]:
        cleaned = content.strip()
        if "```" in cleaned:
            cleaned = cleaned.split("```")[-2] if "```json" in cleaned else cleaned.split("```")[-2]
        try:
            data = json.loads(cleaned)
        except Exception as e:
            logging.warning(f" JSON parsing failed: {e}. Snippet: {cleaned[:200]}")
            return self._default_scores()

        


        for k in ["audience_relevance", "audience_quality", "activity"]:
            try:
                data[k] = float(data.get(k, 5))
            except:
                data[k] = 5.0

        try:
            data["lead_signal"] = int(data.get("lead_signal", 2))
        except:
            data["lead_signal"] = 2

        try:
            data["legal_interest_bonus"] = int(data.get("legal_interest_bonus", 0))
        except:
            data["legal_interest_bonus"] = 0

        base = sum(data[k] for k in ["audience_relevance", "audience_quality", "activity"]) / 3
        data["total"] = round(base + (data["lead_signal"] - 2) * 0.7 + data["legal_interest_bonus"] * 0.3, 1)

        return data






    async def analyze_messages(self, messages: list, channel_username: str = None) -> list:
        
        results = []
        for msg in messages:
            try:
                text = msg.message if hasattr(msg, "message") else str(msg)
                date = getattr(msg, "date", None)
                analysis = await self.analyze_single_message(text, date=date)
                results.append({
                    "channel": channel_username,
                    "date": str(date),
                    "text": text[:2000],
                    **analysis
                })
            except Exception as e:
                logging.error(f"Ошибка анализа сообщения: {e}")
        return results







####################################################################################
class KeywordChannelFinder:
    def __init__(self, client): self.client = client

    async def search_channels_by_keywords(self, keywords, limit_per_keyword=10):
        found = {}
        for kw in keywords:
            try:
                logging.info(f"Поиск каналов по ключевому слову: {kw}")
                result = await self.client(functions.contacts.SearchRequest(q=kw, limit=limit_per_keyword))
                for chat in result.chats:
                    if getattr(chat, "username", None):
                        username = f"@{chat.username}"
                        found[username] = {"username": username, "title": getattr(chat, "title", "")}
                await asyncio.sleep(1)
            except Exception as e:
                logging.error(f"Ошибка поиска по '{kw}': {e}")
        logging.info(f"Найдено {len(found)} уникальных каналов по ключевым словам.")
        return list(found.values())






##########################################
class SimilarChannelFinder:
    def __init__(self, client): self.client = client

    async def find_similar_channels(self, source_channel: str, limit: int = 10):
        similar = []
        try:
            entity = await self.client.get_input_entity(source_channel)
            input_channel = types.InputChannel(channel_id=entity.channel_id, access_hash=entity.access_hash)
            recs = await self.client(GetChannelRecommendationsRequest(channel=input_channel))
            for ch in recs.chats[:limit]:
                if getattr(ch, "username", None):
                    similar.append({
                        "username": f"@{ch.username}",
                        "title": ch.title,
                        "participants_count": getattr(ch, "participants_count", 0)
                    })
            logging.info(f"Для {source_channel} найдено {len(similar)} рекомендаций")
        except Exception as e:
            logging.error(f"Ошибка рекомендаций для {source_channel}: {e}")
        return similar





####################################################################################
class TelegramParser:
    def __init__(self, client): self.client = client

    async def parse_channel_messages(self, channel_username, limit=30):
        msgs = []
        try:
            if not channel_username.startswith("@"):
                channel_username = f"@{channel_username}"
            async for msg in self.client.iter_messages(channel_username, limit=limit):
                if msg and getattr(msg, "text", None) and len(msg.text.strip()) > 10:
                    msgs.append({
                        "id": msg.id,
                        "date": msg.date.isoformat() if msg.date else None,
                        "text": msg.text,
                        "views": getattr(msg, "views", 0),
                        "forwards": getattr(msg, "forwards", 0),
                        "channel": channel_username
                    })
            logging.info(f"Спаршено {len(msgs)} сообщений из {channel_username}")
        except Exception as e:
            logging.error(f"Ошибка парсинга {channel_username}: {e}")
        return msgs









##################################################################################################
class ResultsAggregator:
    def aggregate_channel(self, analyzed_posts: List[Dict[str, Any]]):
        if not analyzed_posts:
            return {
                "audience_relevance": 0.0,
                "audience_quality": 0.0,
                "activity": 0.0,
                "lead_signal": 0.0,
                "legal_interest_bonus": 0.0,
                "total": 0.0
            }

        vals = {
            "audience_relevance": [],
            "audience_quality": [],
            "activity": [],
            "lead_signal": [],
            "legal_interest_bonus": [],
            "total": []
        }




        for p in analyzed_posts:
            for k in vals.keys():
                v = p.get(k)
                if isinstance(v, (int, float)):
                    vals[k].append(float(v))

        agg = {}
        for k in ("audience_relevance", "audience_quality", "activity", "lead_signal", "legal_interest_bonus"):
            agg[k] = round(sum(vals[k]) / len(vals[k]), 2) if vals[k] else 0.0

        agg["total"] = (
            round(sum(vals["total"]) / len(vals["total"]), 2)
            if vals["total"]
            else round(sum(agg[k] for k in ("audience_relevance", "audience_quality", "activity")) / 3.0, 2)
        )

        return agg





    def rank_channels(self, channels_data: Dict[str, Dict[str, Any]]):
        ranked = []
        for ch, data in channels_data.items():
            agg = self.aggregate_channel(data["posts"])
            ranked.append({
                "channel": ch,
                "score": agg["total"],
                "post_count": len(data["posts"]),
                "participants": data.get("participants", 0),
                "agg": agg,
                "top_posts": sorted(data["posts"], key=lambda x: x.get("analysis", {}).get("total", 0), reverse=True)[:2]
            })


        return sorted(ranked, key=lambda x: x["score"], reverse=True)







class ResultsExporter:
    def __init__(self, client, output_channel):
        self.client = client
        self.output_channel = output_channel



####################################################################################################
    async def send_results(self, ranked_channels: List[Dict[str, Any]], top_n: int = None):
        """
        Отправляет результаты анализа. Разбивает длинное сообщение на части ≤ 4000 символов.
        """
        try:
            send_list = ranked_channels if top_n is None else ranked_channels[:top_n]
            header = (
                f"🏆 **ТОП КАНАЛОВ ПО АНАЛИЗУ КОНТЕНТА**\n\n"
                f"*Дата анализа: {datetime.now().strftime('%d.%m.%Y %H:%M')}*\n\n"
            )
            message = header

            for i, ch in enumerate(send_list, 1):
                agg = ch.get("agg", {})
                username = ch.get("channel", "N/A")
                message += (
                    f"{i}. {username}\n"
                    f"   🎯 Релевантность аудитории: `{agg.get('audience_relevance', 0)}/10`\n"
                    f"   👥 Качество аудитории: `{agg.get('audience_quality', 0)}/10`\n"
                    f"   🔁 Активность: `{agg.get('activity', 0)}/10`\n"
                    f"   💰 Сигнал инвестиций: `{agg.get('lead_signal', 0)}/5`\n"
                    f"   ⚖️ Юридический интерес: `{agg.get('legal_interest_bonus', 0)}`\n\n"
                )

            


            if len(message) > 4000:
                logging.warning(f"⚠️ Сообщение слишком длинное ({len(message)} символов) — разбиваю на части.")
            parts = [message[i:i + 4000] for i in range(0, len(message), 4000)]

            for idx, part in enumerate(parts, 1):
                try:
                    await self.client.send_message(self.output_channel, part, parse_mode="markdown")
                    logging.info(f"📤 Отправлена часть {idx}/{len(parts)} длиной {len(part)} символов.")
                    await asyncio.sleep(1)
                except Exception as e:
                    logging.error(f"Ошибка при отправке части {idx}: {type(e).__name__}: {e}")

            logging.info(f" Все результаты успешно отправлены ({len(send_list)} каналов).")

        except Exception as e:
            logging.error(f"Ошибка отправки результатов: {type(e).__name__}: {e}")








######################################################################################
async def main():
    logging.info("Запуск парсера Telegram каналов")

   
    global CONFIG
    CONFIG = load_or_create_config()

    client = TelegramClient(CONFIG["session_name"], CONFIG["api_id"], CONFIG["api_hash"])
    await client.start()


    parser = TelegramParser(client)
    finder = SimilarChannelFinder(client)
    analyzer = ContentAnalyzer(CONFIG["openrouter_api_key"], CONFIG["openrouter_model"], CONFIG["ai_prompt"])
    aggregator = ResultsAggregator()
    exporter = ResultsExporter(client, CONFIG["output_channel"])
    keyword_finder = KeywordChannelFinder(client)

    


    start_channels = await keyword_finder.search_channels_by_keywords(CONFIG["keywords"], 5)
    queue = [ch["username"] for ch in start_channels]
    visited = set()
    all_channels = {}





    logging.info(f"Стартовые каналы: {len(queue)} -> {queue}")




    for depth in range(CONFIG["crawl_depth"]):
        logging.info(f"⤴️ Обход глубины {depth+1}/{CONFIG['crawl_depth']}. Текущая очередь: {len(queue)}")
        next_queue = []
        for username in queue:
            if len(all_channels) >= CONFIG["max_channels"]:
                logging.warning(f"Достигнут лимит max_channels = {CONFIG['max_channels']}, прекращаю сбор новых каналов.")
                queue = []
                break




            if username in visited:
                continue
            visited.add(username)
            logging.info(f"Запрашиваем рекомендации для {username}")
            similar = await finder.find_similar_channels(username, CONFIG["similar_channels_limit"])
            if username not in all_channels:
                all_channels[username] = {"username": username}
            for sim in similar:
                if len(all_channels) >= CONFIG["max_channels"]:
                    logging.warning(f"Достигнут лимит max_channels = {CONFIG['max_channels']}, больше не добавляем.")
                    break
                if sim["username"] not in visited and sim["username"] not in next_queue:
                    next_queue.append(sim["username"])
                    all_channels.setdefault(sim["username"], {
                        "username": sim["username"],
                        "participants": sim.get("participants_count", 0)
                    })
            await asyncio.sleep(1.2)
        queue = next_queue

    logging.info(f"Сбор завершён. Всего уникальных каналов для анализа: {len(all_channels)}")
    print(f"\nСобрано каналов: {len(all_channels)}. Начинаем парсинг и анализ...\n")






    channels_data = {}
    analyzed_count = 0
    for username in list(all_channels.keys()):
        print(f"\n--- Парсинг/анализ канала: {username} ---")
        logging.info(f"Парсинг сообщений {username}")
        msgs = await parser.parse_channel_messages(username, CONFIG["posts_per_channel"])
        if not msgs:
            logging.info(f"Нет сообщений для анализа у {username}")
            continue





        print(f"[{username}] Найдено {len(msgs)} постов — начинаем отправлять в AI для анализа")
        analyzed_posts = await analyzer.analyze_messages(msgs, channel_username=username)
        if analyzed_posts:
            channels_data[username] = {"posts": analyzed_posts, "participants": all_channels.get(username, {}).get("participants", 0)}
            analyzed_count += 1
        await asyncio.sleep(1.0)

    logging.info(f"Анализ завершён. Проанализировано каналов: {analyzed_count}")
    print(f"\nПроанализировано каналов: {analyzed_count}")




    if channels_data:
        ranked = aggregator.rank_channels(channels_data)
        


        await exporter.send_results(ranked, top_n=None)
        
        

        print("\n" + "="*60)
        print("ФИНАЛЬНЫЕ РЕЗУЛЬТАТЫ:")
        print("="*60)
        for i, ch in enumerate(ranked, 1):
            agg = ch.get("agg", {})
            print(f"{i}. {ch['channel']} - Total: {ch['score']}/10 (q:{agg.get('quality')}, r:{agg.get('relevance')}, e:{agg.get('expertise')}, u:{agg.get('usefulness')})")
    else:
        logging.warning("Нет данных для анализа — ничего не отправлено")
        print("Нет данных для анализа — завершение")



    await client.disconnect()
    logging.info("Работа завершена")




if __name__ == "__main__":
    asyncio.run(main())
