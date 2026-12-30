import os
import asyncio
import re
import feedparser

import subprocess
import edge_tts

from datetime import datetime, timedelta
from google import genai
from xml.etree import ElementTree as ET

import time
from google.genai import errors



# 1. Topic RSS Feeds Mapping
FEEDS = {
    # 1. Global News
    "Global News": "https://feeds.bbci.co.uk/news/world/rss.xml",

    # 2. UK News
    "UK News": "https://feeds.bbci.co.uk/news/uk/rss.xml",

    # 3. London Events & Headlines
    "London Events": "https://feeds.bbci.co.uk/news/england/london/rss.xml",

    # 4. Ruislip & Local Hillingdon News
    "Ruislip Local News": "https://ruisliplive.co.uk/news/rss.xml",

    # 5. Financial Markets & Economy
    "Financial Markets - BBC": "https://feeds.bbci.co.uk/news/business/rss.xml",
    "Financial Markets - Yahoo": "https://feeds.finance.yahoo.com/rss/2.0/headline?s=^GSPC,MSFT,NVDA,TSLA&region=US&lang=en-US",
    "Financial Times": "https://www.ft.com/companies?format=rss",

    # 6. Risk & Regulatory News
    "Bank of England & PRA": "https://www.bankofengland.co.uk/rss/news",
    "European Central Bank": "https://www.ecb.europa.eu/rss/press.html",
    "BIS & Basel Regulations": "https://www.bis.org/doclist/all_pressrels.rss",

    # 7. AI Models & Technology
    "AI Models": "https://techcrunch.com/category/artificial-intelligence/feed/",

    # 8. Self Driving Cars & Autonomous Vehicles
    "Self Driving Cars - Motor1": "https://techcrunch.com/category/transportation/feed/",
    "Waymo": "https://waymo.com/blog/rss.xml",

    # 9. Maths Breakthroughs
    "Maths Breakthroughs": "https://www.quantamagazine.org/mathematics/feed/",

    # 10. Pharma & Clinical Trials
    "Pharma Research": "https://www.biopharmadive.com/feeds/news/",

    # 11. Manchester United
    "Manchester United": "https://feeds.bbci.co.uk/sport/football/teams/manchester-united/rss.xml",
}


# 2. Fetch RSS News Summaries
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "DailyPodcastBot/1.0"
)


def fetch_rss_summaries():
    gathered_text = ""
    # Cutoff time: 48 hours ago
    two_days_ago = datetime.utcnow() - timedelta(days=2)
    
    for category, url in FEEDS.items():
        print(f"Checking RSS feed: {category}")
        try:
            # User agent helps prevent HTTP blocks
            feed = feedparser.parse(
                url,
                agent=USER_AGENT
            )
            if not feed.entries:
                print(
                    f"WARNING: No articles found in {category}"
                )
                continue
            print(
                f"Found {len(feed.entries[:5])} "
                f"articles in {category}"
            )

            gathered_text += (
                f"\n=== CATEGORY: {category} ===\n"
            )

            for entry in feed.entries[:5]:
                # Check publication date if available
                pub_parsed = entry.get('published_parsed') or entry.get('updated_parsed')
                if pub_parsed:
                    entry_date = datetime.fromtimestamp(time.mktime(pub_parsed))
                    if entry_date < two_days_ago:
                        continue  # Skip stories older than 2 days

                title = entry.get("title","No Title")
                raw_summary = entry.get("summary",entry.get("description","No Summary"))

                # Remove HTML tags and clean text
                summary_clean = re.sub(
                    r"<[^>]+>",
                    "",
                    raw_summary
                ).strip()[:800]

                gathered_text += (
                    f"- Title: {title}\n"
                    f"  Summary: {summary_clean}\n"
                )

        except Exception as e:
            print(
                f"WARNING: Could not read {category}. "
                f"Reason: {e}"
            )

    return gathered_text


# 3. Generate Podcast Script Using Gemini
def generate_script(raw_news):
    api_key = os.environ.get("GEMINI_API_KEY")

    if not api_key:
        raise ValueError(
            "GEMINI_API_KEY environment variable is missing."
        )

    client = genai.Client(api_key=api_key)

    prompt = f"""
You are the executive producer and scriptwriter for a daily
5 to 7 minute personalized podcast called "Daily Catchup".

STORY SELECTION & FRESHNESS RULES:
    - Select 5 to 7 of the most significant and FRESH stories from the provided news below.
    - ONLY focus on news published in the last 24 to 48 hours. Ignore quiet, stale, or routine updates.
    - Do NOT repeat generic historical background unless directly relevant to today's new development.

Format:
A natural, dynamic 2-host conversation between:

- Host A (James): Warm, engaging UK news anchor who leads
  the show and asks great questions.

- Host B (Claire): Sharp financial, tech, and sports analyst
  who provides deep context and insights.

Ensure natural transitions between topics.

Keep the conversation engaging, conversational, and concise.

CRITICAL OUTPUT FORMAT:
Output ONLY line-by-line dialogue in this exact format:

James: [James's dialogue line]
Claire: [Claire's dialogue line]

Raw Daily News Context:
{raw_news}
"""
    max_retries = 5
    retry_delay = 15  # Initial wait time in seconds

    for attempt in range(1, max_retries + 1):
        try:
            print(
                f"Generating script with Gemini "
                f"(Attempt {attempt}/{max_retries})..."
            )
            response = client.models.generate_content(
                model="gemini-3.5-flash-lite",
                contents=prompt,
            )
            return response.text

        except (errors.ServerError, errors.APIError, Exception) as e:
            print(f"Gemini API attempt {attempt} failed: {e}")
            if attempt < max_retries:
                print(
                    "Model busy/unavailable. "
                    f"Waiting {retry_delay} seconds before retrying..."
                )
                time.sleep(retry_delay)
                retry_delay *= 2  # Exponential backoff: 15s, 30s, 60s, 120s
            else:
                print("All retry attempts exhausted.")
            raise e


# 4. Synthesize Audio Using Edge TTS
async def synthesize_audio(script_text, output_mp3_path):
    lines = script_text.strip().split("\n")
    audio_chunks = []
    prev_text = ""

    for idx, raw_line in enumerate(lines):
        line = raw_line.strip()
        
        # Clean markdown bolding like **James**: or **Claire**:
        line_clean = re.sub(r'^\**([A-Za-z]+)\**:\s*', r'\1: ', line)

        if line_clean.startswith("James:"):
            text = line_clean.replace("James:", "", 1).strip()
            voice = "en-GB-ThomasNeural" # UK Male Voice
        elif line_clean.startswith("Claire:"):
            text = line_clean.replace("Claire:", "", 1).strip()
            voice = "en-GB-MaisieNeural" # Fluid UK Female Voice
        else:
            continue
        
        # Skip empty lines or duplicate consecutive lines
        if not text or text == prev_text:
            continue
        prev_text = text
        temp_file = f"temp_{idx:04d}.mp3"
        
        # Adding slight rate adjustment makes speech sound more conversational 
        communicate = edge_tts.Communicate(text, voice, rate="+15%")
        await communicate.save(temp_file)
        audio_chunks.append(temp_file)

    # Cleanly concat MP3 files using ffmpeg (strips duplicate ID3 headers) 
    list_file = "file_list.txt"
    with open(list_file, "w") as f:
        for chunk in audio_chunks:
            f.write(f"file '{chunk}'\n")
    subprocess.run([ "ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", list_file, "-c", "copy", output_mp3_path], check=True)
    
    # Clean up temporary chunk files 
    os.remove(list_file)
    for chunk in audio_chunks:
        if os.path.exists(chunk):
            os.remove(chunk)


# 5. Update Podcast RSS Feed
def update_rss_feed(ep_filename, ep_title, repo_owner, repo_name):
    os.makedirs("docs", exist_ok=True)

    feed_path = "docs/feed.xml"

    base_url = (
        f"https://{repo_owner}.github.io/{repo_name}"
    )

    audio_url = f"{base_url}/{ep_filename}"

    rss = f"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0">
    <channel>
        <title>Daily Catchup</title>
        <link>{base_url}</link>
        <description>Your personalised daily news podcast.</description>
        <language>en-gb</language>
        <item>
            <title>{ep_title}</title>
            <description>Your daily news briefing.</description>
            <enclosure
                url="{audio_url}"
                length="0"
                type="audio/mpeg"
            />
            <guid>{audio_url}</guid>
            <pubDate>{datetime.now().strftime("%a, %d %b %Y %H:%M:%S +0000")}</pubDate>
        </item>
    </channel>
</rss>
"""

    with open(feed_path, "w", encoding="utf-8") as f:
        f.write(rss)


# 6. Main Podcast Workflow
async def main():
    print("Fetching RSS news...")

    news_text = fetch_rss_summaries()

    if not news_text.strip():
        raise ValueError("No RSS news was retrieved.")

    print("Generating podcast script with Gemini...")

    script = generate_script(news_text)

    if not script:
        raise ValueError("Gemini returned an empty podcast script.")

    os.makedirs("docs/episodes", exist_ok=True)

    date_str = datetime.now().strftime("%Y-%m-%d")

    mp3_filename = f"episodes/{date_str}.mp3"

    full_mp3_path = f"docs/{mp3_filename}"

    print("Synthesizing audio with Edge-TTS...")

    await synthesize_audio(script, full_mp3_path)

    repo_slug = os.environ.get(
        "GITHUB_REPOSITORY",
        "user/repo"
    )

    owner, repo = repo_slug.split("/", 1)

    print("Updating Podcast RSS feed...")

    update_rss_feed(
        mp3_filename,
        f"Daily Briefing - {date_str}",
        owner,
        repo
    )

    print("Complete!")


# 7. Run Script
if __name__ == "__main__":
    asyncio.run(main())
