import aiohttp
import requests
# import html.parser
import bs4

headers = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/129.0.0.0 Safari/537.36"
}


async def scrape_paragraph(id: str):

    async with aiohttp.ClientSession() as session:
        async with session.get("https://pmc.ncbi.nlm.nih.gov/articles/PMC{}/".format(id), headers={
            'User-Agent': "Mozilla/5.0 (Windows NT 11.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/134.0.6998.166 Safari/537.36"
        }) as response:
            resp = await response.text()

    # print(resp)

    # resp = requests.get("https://pmc.ncbi.nlm.nih.gov/articles/PMC{}/".format(id), headers=headers)
    soup = bs4.BeautifulSoup(resp, 'html.parser')
    e = soup.find('section', class_="main-article-body",  recursive=True).find_all("section")
    figures = soup.find_all('figure', recursive=True)
    abstract = soup.find('section', class_="abstract", recursive=True)
    kwds = soup.find('section', class_="kwd-group", recursive=True)
    refs = soup.find('section', class_="ref-list", recursive=True)
    assoc_data = soup.find('section', class_="associated-data", recursive=True)
    supplementary_materials = soup.find('section', class_="supplementary-materials", recursive=True)
    data_statement = soup.find('section', class_="data-availability-statement", recursive=True)

    if abstract: abstract.decompose()
    if kwds: kwds.decompose()
    if refs: refs.decompose()
    if assoc_data: assoc_data.decompose()
    if supplementary_materials: supplementary_materials.decompose()
    if data_statement: data_statement.decompose()

    figures_separated = []
    for f in figures:
        figures_separated.append([f.find("figcaption").get_text(strip=True), f.find("img", recursive=True).get_attribute_list("src")])
        f.decompose()

    paragraphs = []
    for el in e:
        if el.get_text().strip() != "":
            title, content = el.get_text().split("\n", 1)
            paragraphs.append([title, content])

    return {"paragraphs": paragraphs, "figures": figures_separated}

if __name__ == "__main__":
    scrape_paragraph("9582271")