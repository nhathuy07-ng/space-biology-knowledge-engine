import asyncio
import json
from concurrent.futures.process import ProcessPoolExecutor
from concurrent.futures.thread import ThreadPoolExecutor
import numpy
from fastapi import routing
import psycopg2_pool
import os
from dotenv import load_dotenv
from fastapi.responses import JSONResponse
from typing import List

from pydantic import BaseModel
from sentence_transformers import SentenceTransformer
from numpy import ndarray

from google import genai
import ast
import scraper
import aiofiles

load_dotenv()

class ContrastSource(BaseModel):
    key_findings: List[str]

pool = psycopg2_pool.ThreadSafeConnectionPool(minconn=5, maxconn=20, user=os.getenv("POSTGRES_USER"), password=os.getenv("POSTGRES_PWD"), host=os.getenv("POSTGRES_HOST"), port=os.getenv("POSTGRES_PORT"), database=os.getenv("POSTGRES_DB") )
rt = routing.APIRouter(prefix="/analysis")

embedding_model: SentenceTransformer = None

# Document analysis

## Interaction map generation:
#   object -- experiment, environment
#   object + condition --> behaviors

## Return abstracts + key findings (LLM)

## Related articles: close embeddings OR same important topics
## --> Allow users to get key findings, compare and contrast with related articles

## To get key findings:
# LLM (abstract + prompt (what to search for)) --> Queries --> RAG
# Use per-paragraph embedding (use disk cache server-side and erase after N days)

def llm_query_text(query: str, model: str = "gemini-flash-latest", thinking_budget: int = 1024, output_tokens: int = 1200):
    client = genai.Client(
        api_key=os.getenv("GEMINI_API_KEY"),
    )

    # model = m
    contents = [
        genai.types.Content(
            role="user",
            parts=[
                genai.types.Part.from_text(text=query),
            ],
        ),
    ]
    generate_content_config = genai.types.GenerateContentConfig(
        temperature=0.25,
        max_output_tokens=output_tokens,
        thinking_config=genai.types.ThinkingConfig(
            thinking_budget=thinking_budget,
        ),

    )

    response = client.models.generate_content(
            model=model,
            contents=contents,
            config=generate_content_config,
    )

    return response.text

def init_model():
    global embedding_model
    if embedding_model == None:
        embedding_model = SentenceTransformer("./model/medembed", backend="onnx")

nlp_pool = ProcessPoolExecutor(3, initializer=init_model)
scraper_pool = ThreadPoolExecutor(6)

def generate_embeds(paragraphs: List[str]) -> ndarray:
    global embedding_model
    embedding_model.encode(paragraphs)
    return paragraphs

async def handle_key_findings(id: str):
    loop = asyncio.get_running_loop()
    result = await scraper.scrape_paragraph(id)

    # Get abstract
    abstract = None
    with pool.getconn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT abstract FROM articles WHERE pmcid=%s", (id,))
            abstract = cur.fetchone()[0]

    paragraphs = result["paragraphs"]
    figures = result["figures"]

    llm_prompt = """
        Analyze the abstract and list of section headings from the provided space bioscience paper. Select only the headings that are most likely to contain the key findings and supporting evidence. Output the result as a single newline-delimited list of the selected headings. Do not include explanations, summaries, or additional text.    

        Abstract:
        {}\n
        Heading List:
        {}\n
        """.format(abstract, ",".join([paragraph[0] for paragraph in paragraphs]))

    queries = await loop.run_in_executor(scraper_pool, llm_query_text, llm_prompt, "gemini-flash-lite-latest")
    queries = queries.split("\n")

    s_paragraphs = "\n".join(["{}\n{}".format(pa[0], pa[1]) for pa in paragraphs if (pa[0] in queries)])

    llm_prompt_step2 = """
            Analyze the abstract and sections from the provided space bioscience paper. Isolate the research goal, key findings and gaps in research. Think if needed.
            Respond with a single JSON Object of the following form. Do not include explanations, summaries, or additional text.

            "research_goal": [],
            "key_findings": [],
            "research_gaps": []

            --- Begin input ---
            Abstract:
            {}
            Sections:
            {}
            --- End of input ---
        """.format(abstract, s_paragraphs)

    key_findings_return = await loop.run_in_executor(scraper_pool, llm_query_text, llm_prompt_step2,
                                                     "gemini-flash-latest", 1024, 2000)

    return {"f": figures, "d": json.loads(
        key_findings_return[key_findings_return.find('{'):key_findings_return.rfind('}') + 1])
            }

async def key_findings_cached(id: str):
    if os.path.exists("./tmp/keyfindings_{}".format(id)):
        async with aiofiles.open("./tmp/keyfindings_{}".format(id), "r") as o:
            result = await o.read()
            result = json.loads(result)
            return result
    else:
        result = await handle_key_findings(id)
        async with aiofiles.open("./tmp/keyfindings_{}".format(id), "w") as o:
             await o.writelines([ json.dumps(result) ])

        return result

@rt.get("/abstract/{id}")
async def return_abstract(id: str) -> JSONResponse:
    data = None
    with pool.getconn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT abstract, abstract_embed FROM articles WHERE pmcid=%s", (id,))
            data = cur.fetchone()
    return JSONResponse({"d": data[0], "e": data[1]})

@rt.get("/topics/{id}")
async def return_topics(id: str) -> JSONResponse:
    data = None
    with pool.getconn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT DISTINCT topic, important FROM topics WHERE article_pmcid=%s", (id,))
            data = cur.fetchall()

    return JSONResponse([{"topics": d[0], "important": d[1]} for d in data])

@rt.get("/contrast_paper_findings/{this_id}/{other_id}")
async def contrast_paper_findings(this_id: str, other_id: str):

    if this_id == other_id:
        return JSONResponse({"similarity": 1.0, "contrasts": []})

    with pool.getconn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT abstract_embed::vector FROM articles WHERE pmcid=%s OR pmcid=%s", (this_id, other_id))
            this_embed, other_embed = [ast.literal_eval(x[0]) for x in cur.fetchall()]

            cur.execute("SELECT abstract FROM articles WHERE pmcid=%s OR pmcid=%s", (this_id, other_id))
            this_abstract, other_abstract = [x[0] for x in cur.fetchall()]

    # Calculate cosine similarity of normalized vectors
    similarity = numpy.dot(this_embed, other_embed)
    if similarity < 0.4:
    # this_paper = key_findings_cached(this_id)
    # other_paper = key_findings_cached(other_id)
        return JSONResponse({"similarity": similarity, "contrasts": []})
    else:

        this_paper, other_paper = await asyncio.gather(key_findings_cached(this_id), key_findings_cached(other_id))
        llm_prompt_find_contrast = """
            You are given the abstracts and key findings of two space bioscience research papers. Carefully analyze both
            papers and identify:
            - Agreements: findings, conclusions, or interpretations that both papers share.
            - Disagreements: conflicting results, interpretations or methodologies.
            - Unique_to_paper_2: Insights, findings, or perspectives presented in Paper 2 that are absent or underexplored in Paper 1.
            
            Return your response strictly as a single JSON object in the following format:
            {{
            
            "agreements": [
                "..."
            ],
            "disagreements": [
                {{
                    "paper_1": "...",
                    "paper_2": "..."
                }}
            ],
            "unique_to_paper_2": [
                "..."
            ]
            
            }}
            
            --- Research paper 1 ---
            Abstract: {}
            Research goals: {}
            Key findings: {}
            Research gaps: {}
            
            --- Research paper 2 ---
            Abstract: {}
            Research goals: {}
            Key findings: {}
            
        """.format(
            str(this_abstract),
            this_paper["d"]["research_goal"],
            this_paper["d"]["key_findings"],
            this_paper["d"]["research_gaps"],
            str(other_abstract),
            other_paper["d"]["research_goal"],
            other_paper["d"]["key_findings"]
        )

        loop = asyncio.get_running_loop()
        result = await loop.run_in_executor(scraper_pool, llm_query_text, llm_prompt_find_contrast, "gemini-flash-latest", 2000, 3000)

        return JSONResponse({"r": json.loads(result[result.find('{'):result.rfind('}')+1])})

@rt.get("/similar_papers/{id}")
async def similar_papers(id: str):
    # Get this paper's topic
    related_articles = []
    with pool.getconn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT DISTINCT topic FROM topics WHERE article_pmcid=%s", (id,))
            topics = [x[0] for x in cur.fetchall()]

            if (len(topics) != 0):
                cur.execute("SELECT DISTINCT article_pmcid FROM topics WHERE important = true AND topic = ANY(%s)", (topics, ))
                pmcids = [x[0] for x in cur.fetchall()]
                cur.execute("SELECT abstract_embed FROM articles WHERE pmcid = %s", (id, ))
                abstract_embed = cur.fetchone()
                cur.execute("SELECT pmcid, title FROM articles WHERE pmcid = ANY(%s) ORDER BY abstract_embed <-> %s::vector", (pmcids, abstract_embed))
                related_articles = cur.fetchall()

    return JSONResponse({"related_articles": related_articles, "topics": topics})

@rt.get("/key_findings/{id}")
async def key_findings(id: str):
    result = await key_findings_cached(id)
    return JSONResponse(result)
