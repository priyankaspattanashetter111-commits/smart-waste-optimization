import streamlit as st

from modules import data_manager as db
from modules import pages

st.set_page_config(page_title="Waste Collection Planner", page_icon=":material/compost:", layout="wide")
db.initialize()
st.html(f'<style>{(db.ROOT / "assets" / "theme.css").read_text(encoding="utf-8")}</style>')

with st.sidebar:
    st.html("""
    <div class="brand"><div class="brand-icon" aria-hidden="true">↻</div>
    <div><strong>Waste Collection Planner</strong><span>Municipal operations</span></div></div>
    """)

pages.OVERVIEW = st.Page(pages.overview, title="Overview", icon=":material/dashboard:", default=True)
pages.BINS = st.Page(pages.bins_page, title="Waste bins", icon=":material/delete:", url_path="bins")
pages.MAP = st.Page(pages.map_page, title="Collection map", icon=":material/map:", url_path="map")
pages.PLANNER = st.Page(pages.planner, title="Route planner", icon=":material/route:", url_path="planner")
pages.RESULTS = st.Page(pages.results, title="Route results", icon=":material/local_shipping:", url_path="results")
pages.IMPACT = st.Page(pages.impact_page, title="Environmental impact", icon=":material/eco:", url_path="impact")
pages.HISTORY = st.Page(pages.history_page, title="Reports & history", icon=":material/history:", url_path="history")
pages.SIMULATION = st.Page(pages.simulation, title="What-if simulation", icon=":material/science:", url_path="simulation")

selected = st.navigation({
    "Operations": [pages.OVERVIEW, pages.BINS, pages.MAP, pages.PLANNER],
    "Evaluation": [pages.RESULTS, pages.IMPACT, pages.HISTORY, pages.SIMULATION],
})
with st.sidebar:
    st.divider()
    st.caption("Environmental Science prototype")
    st.caption("Local workspace · SQLite")
selected.run()
