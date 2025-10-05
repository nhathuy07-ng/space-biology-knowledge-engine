import os
from json.encoder import encode_basestring
import pprint
import psycopg2
from dotenv import load_dotenv
from pydantic import BaseModel
from typing import List, Dict, Optional, Set
from pathlib import Path
import xml.etree.ElementTree

from sentence_transformers import SentenceTransformer

print("loading model...")
model = SentenceTransformer("./model/medembed", backend="onnx", device="cuda")
print("load model finished")

class Article(BaseModel):
    pmcid: str
    title: str
    abstract: str = None
    abstract_embed: Optional[List[float]] = None
    authors: List[str]
    keywords: List[str]
    topics: Optional[List[List[str]]]

class Topic(BaseModel):
    topic: str
    importance: int
    referred: int
    article_pmcids: Set[str]
    important_article_pmcids: Set[str]

def load_into_db(articles: List[Article]):
    conn = psycopg2.connect(os.getenv("POSTGRES_STRING"))
    with conn.cursor() as cursor:
        for a in articles:
            cursor.execute("insert into articles (pmcid, title, abstract, abstract_embed, authors, keywords) values (%s, %s, %s, %s::vector, %s, %s)", (a.pmcid, a.title, a.abstract, a.abstract_embed, a.authors, a.keywords))
        conn.commit()

def load_topics_into_db(topics:Dict[str, Topic] ):
    conn = psycopg2.connect(os.getenv("POSTGRES_STRING"))
    with conn.cursor() as cursor:
        for k, v in topics.items():
            for a in v.article_pmcids:
                important = a in v.important_article_pmcids
                cursor.execute("insert into topics (topic, article_pmcid, important) values (%s, %s, %s)", (v.topic, a, important))
        conn.commit()

def generate_embedding(articles: List[Article]):
    return model.encode([a.abstract for a in articles])

def parse_jats() -> List[Article]:
    article_stores = []
    files = os.listdir("jats")
    for file in files:
        if (file.endswith(".xml")):
            # Parse abstract, title and author group
            with open(Path("jats") / file) as o:
                e = xml.etree.ElementTree.fromstring(o.read())
                e_abstract = e.find("article").find("front").find("article-meta").find("abstract")
                s_abstract = ""
                s_title = "".join(e.find("article").find("front").find("article-meta").find("title-group").find("article-title").itertext()).split("\n", 1)[0]
                e_author_group = e.find("article").find("front").find("article-meta").find("contrib-group")
                s_authors = []
                if e_author_group != None:
                    e_authors = e_author_group.findall("contrib")
                    for e_author in e_authors:
                        s_authors.append("{}".format(
                            ", ".join(e_author.find("name").itertext())))

                if e_abstract != None:
                    # print(file, s_title.strip())
                    for t in e_abstract.itertext():
                        s_abstract += t
                # Clean abstract
                if "SUMMARY" in s_abstract:
                    s_abstract.removeprefix("SUMMARY")
                elif 'Summary' in s_abstract:
                    s_abstract.removeprefix("Summary")
                elif 'Abstract' in s_abstract:
                    s_abstract.removeprefix("Abstract")
                elif 'ABSTRACT' in s_abstract:
                    s_abstract.removeprefix("ABSTRACT")

                # Get keywords
                e_kwdgroup = e.find("article").find("front").find("article-meta").find("kwd-group")
                s_kwds: List[str] = []
                if (e_kwdgroup != None):
                    e_kwds = e_kwdgroup.findall("kwd")
                    s_kwds.extend([e_kwd.text.lower() for e_kwd in e_kwds if e_kwd.text != None])

            s_topics = ""
            with open(Path("nbib") / file.replace(".xml", ".nbib")) as o:
                topics = []

                for line in o.readlines():
                    if line.startswith("MH  "):
                        topics.extend([[e.strip().title() for e in t.split("/")] for t in line.removeprefix("MH  -").strip().split(",")])
                # pprint.pprint(file)
                # pprint.pprint(topics)
                important_topics = []
                for topic in topics:
                    for subtopic in topic:
                        if "*" in subtopic:
                            # print("has important topic")
                            important_topics.append(topic)
                            break

            article_store = Article(pmcid=file.removeprefix("PMC").removesuffix(".xml"), title=s_title, abstract=s_abstract, authors=s_authors, keywords=s_kwds, topics=topics)
            article_stores.append(article_store)

    return article_stores

def create_topic_map(articles: List[Article]) -> Dict[str, Topic]:
    topics: Dict[str, Topic] = {}

    # Create topics
    for article in articles:
        for topic in article.topics:
            parent_topic = topic[0]
            child_topics = topic[1:]
            # Create parent_topic
            if parent_topic.removeprefix('*') not in topics:
                topics[parent_topic.removeprefix('*')] = Topic(topic=parent_topic.removeprefix('*'), referred=0, importance=0, article_pmcids=set(), important_article_pmcids=set())

            topics[parent_topic.removeprefix('*')].referred += 1
            topics[parent_topic.removeprefix('*')].article_pmcids.add(article.pmcid)
            if parent_topic.startswith('*'):
                topics[parent_topic.removeprefix('*')].importance += 1
                topics[parent_topic.removeprefix('*')].important_article_pmcids.add(article.pmcid)

            # Create child topic
            for child_topic in child_topics:
                if "{}/{}".format(parent_topic.removeprefix('*'), child_topic.removeprefix('*')) not in topics:
                    topics["{}/{}".format(parent_topic.removeprefix('*'), child_topic.removeprefix('*'))] = Topic(topic="{}/{}".format(parent_topic.removeprefix('*'), child_topic.removeprefix('*')), referred=0, importance=0, article_pmcids=set(), important_article_pmcids=set())

                topics["{}/{}".format(parent_topic.removeprefix('*'), child_topic.removeprefix('*'))].referred += 1
                topics["{}/{}".format(parent_topic.removeprefix('*'), child_topic.removeprefix('*'))].article_pmcids.add(article.pmcid)

                if child_topic.startswith('*'):
                    topics["{}/{}".format(parent_topic.removeprefix('*'), child_topic.removeprefix('*'))].importance += 1
                    topics["{}/{}".format(parent_topic.removeprefix('*'), child_topic.removeprefix('*'))].important_article_pmcids.add(article.pmcid)

    return topics
if __name__ == "__main__":
    load_dotenv()
    print("parsing files")
    articles = parse_jats()
    topics: Dict[str, Topic] = create_topic_map(articles)
    print("generating embeds")
    embeds = generate_embedding(articles)
    print("saving embeds")
    for article, embed in zip(articles, embeds):
        article.abstract_embed = embed.tolist()
    print("writing to db")
    # load_into_db(articles)
    load_topics_into_db(topics)

    print(embeds.shape)
    pprint.pprint(topics)
