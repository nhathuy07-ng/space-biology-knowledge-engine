import asyncio
import pathlib
import time

import aiofiles
from fastapi.routing import APIRouter
from starlette.responses import JSONResponse
import re
import psycopg2_pool
from typing import List
from concurrent.futures.thread import ThreadPoolExecutor
import os
rt = APIRouter(prefix="/explore")
pool = psycopg2_pool.ThreadSafeConnectionPool(minconn=5, maxconn=20, user=os.getenv("POSTGRES_USER"), password=os.getenv("POSTGRES_PWD"), host=os.getenv("POSTGRES_HOST"), port=os.getenv("POSTGRES_PORT"), database=os.getenv("POSTGRES_DB") )
tpool = ThreadPoolExecutor(6)

def do_query(qs: List[str], title_only: bool = False, return_all = False, topics: List[str] = []):
    with pool.getconn() as conn:
        with conn.cursor() as cur:
            print(len(topics))
            # filter by topic if it's specified
            if len(topics) != 0:
                cur.execute("SELECT DISTINCT article_pmcid FROM topics WHERE topic = ANY(%s)", (topics, ))
                valid_pmcids = [x[0] for x in cur.fetchall()]
                if len(valid_pmcids) == 0:
                    return []

            if not title_only:

                if len(topics) == 0:
                    cur.execute("SELECT pmcid, title, authors FROM articles WHERE pmcid ~* ANY(%s) OR title ~* ANY(%s) OR array_to_string(authors::text[], ', ') ~* ANY(%s) OR array_to_string(keywords::text[], ', ') ~* ANY(%s) OR abstract ~* ANY(%s)", (
                        qs, qs, qs, qs, qs
                    ))
                else:
                    cur.execute("SELECT pmcid, title, authors FROM articles WHERE pmcid = ANY(%s) AND (pmcid ~* ANY(%s) OR title ~* ANY(%s) OR array_to_string(authors::text[], ', ') ~* ANY(%s) OR array_to_string(keywords::text[], ', ') ~* ANY(%s) OR abstract ~* ANY(%s))", (
                        valid_pmcids, qs, qs, qs, qs, qs
                    ))
            else:
                if len(topics) == 0:
                    cur.execute("SELECT pmcid, title, authors FROM articles WHERE pmcid ~* ANY(%s) OR title ~* ANY(%s)", (
                        qs, qs
                    ))
                else:
                    cur.execute("SELECT pmcid, title, authors FROM articles WHERE pmcid = ANY(%s) AND (pmcid ~* ANY(%s) OR title ~* ANY(%s))", (
                        valid_pmcids, qs, qs
                    ))
            matches = []
            if return_all:
                matches = cur.fetchall()
                print(matches)
            else:
                matches = cur.fetchmany(50)

    return [{"pmcid": m[0], "title": m[1], "authors": m[2]} for m in matches]

def do_topic_aggregation(important_only: bool = True):
    with pool.getconn() as conn:
        with conn.cursor() as cur:
            if not important_only:
                cur.execute("SELECT topic, count(*) FROM topics WHERE NOT topic LIKE '%/%' GROUP BY topic ORDER BY count(*) DESC LIMIT 30")
            else:
                cur.execute("SELECT topic, count(*) FROM topics WHERE important = TRUE and NOT topic LIKE '%/%' GROUP BY topic ORDER BY count(*) DESC LIMIT 30")
            return cur.fetchall()

def do_topic_aggregation_all(important_only: bool = False):
    with pool.getconn() as conn:
        with conn.cursor() as cur:
            if not important_only:
                cur.execute(
                    "SELECT topic, count(*) FROM topics GROUP BY topic ORDER BY count(*) DESC")
            else:
                cur.execute(
                    "SELECT topic, count(*) FROM topics WHERE important = TRUE GROUP BY topic ORDER BY count(*) DESC")
            return cur.fetchall()

def find_all_with_same_topic(topic: str):
    with pool.getconn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT DISTINCT article_pmcid FROM topics WHERE topic=%s", (topic, ))
            ids = [x[0] for x in cur.fetchall()]
            cur.execute("SELECT pmcid, title, authors FROM articles WHERE pmcid = ANY(%s)", (ids,))
            return [{"id": x[0], "title": x[1], "authors": x[2]} for x in cur.fetchall()]

@rt.get("/full_text_query/")
async def query(q: str, title_only: bool = False, return_all: bool = False, topics: str = ""):
    # Parse queries using the following rules
    # If "aa bb" --> search for this whole phrase
    # If aa bb --> search for aa OR bb
    parsed_queries = []
    _q = q
    parsed_queries = re.findall(r'"[^"]+"', q)
    # strict_matches
    for s in parsed_queries:
        _q = _q.replace(s, "")
    _q = _q.split()
    # \m and \M for precise matching
    parsed_queries = ["\\m{}\\M".format(x.strip("\"")) for x in parsed_queries]
    # .* for more relaxed matching (sub-word search)
    parsed_queries.extend([".*{}.*".format(x.strip()) for x in _q])

    loop = asyncio.get_running_loop()
    if topics:
        matches = await loop.run_in_executor(tpool, do_query, parsed_queries, title_only, return_all, topics.split(","))
    else:
        matches = await loop.run_in_executor(tpool, do_query, parsed_queries, title_only, return_all, [])
    return JSONResponse({"q": parsed_queries, "m": matches, "topics": topics})

@rt.get("/aggregate-leading-topics/")
async def aggregate_leading_topics(important_only: bool=True):
    loop = asyncio.get_running_loop()
    result = await loop.run_in_executor(tpool, do_topic_aggregation, important_only)
    return JSONResponse({"t": result})

@rt.get("/aggregate-all-topics/")
async def aggregate_all_topics():
    loop = asyncio.get_running_loop()
    result = await loop.run_in_executor(tpool, do_topic_aggregation_all)
    return JSONResponse({"t": result})

@rt.get("/get-articles-by-topic")
async def get_articles_by_topic(topic: str):
    loop = asyncio.get_running_loop()
    result = await loop.run_in_executor(tpool, find_all_with_same_topic, topic)
    return JSONResponse({"t": result})

@rt.get("/count-researches-over-time")
async def count_researches_over_time(topic: str):
    loop = asyncio.get_running_loop()
    result = await loop.run_in_executor(tpool, find_all_with_same_topic, topic)
    timestamps = []
    for r in result:
        async with aiofiles.open("nbib/PMC{}.nbib".format(r["id"])) as o:
            for line in await o.readlines():
                if line.startswith("MHDA- "):
                    # MHDA- 2010/07/01 06:00
                    d, m = line.removeprefix("MHDA- ").split("/")[0:2]
                    timestamps.append("{}-{}-01".format(d,m))
                    break

    timestamps.sort()
    cumulative_sum_map = {}
    for i, t in enumerate(timestamps, 1):
        cumulative_sum_map[t] = i

    return JSONResponse(cumulative_sum_map)


@rt.get("/invoke-image-search")
async def invoke_image_search_cached(queries: str):
    # TODO: do later
    # Queries: comma-delimited
    return JSONResponse({})