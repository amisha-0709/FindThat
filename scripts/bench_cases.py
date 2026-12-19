"""Labelled cases for scripts/bench.py: needle items and the queries that
should find them.

Every query has a kind, so the report can show where search is weak:

* exact      words that appear in the item ("INV-20931", "kafka exactly once")
* paraphrase other words for the same thing ("curry with cashews")
* time       a remembered time ("…from yesterday", "…last week")
* source     a remembered source or look ("screenshot", "bookmark", "purple")
* group      several right answers ("my invoices"): Precision@5 counts them

Needles are written by hand so their language is varied; the filler they
hide in (bench.filler) reuses the same vocabulary on purpose.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from storage.models import Item

NOW = datetime(2026, 12, 19, 10, 0)


def ago(days: float) -> str:
    return (NOW - timedelta(days=days)).isoformat(timespec="seconds")


def _n(id_, source, title, content="", days=10.0, ref="", colours=(), location="", parent=""):
    if source in ("history", "bookmark") and not ref:
        ref = f"https://{id_.replace('_', '-')}.example/"
    return Item(id=id_, parent_id=parent, source_type=source, title=title, content=content,
                original_reference=ref, timestamp=ago(days),
                visual_attributes=list(colours), location=location)


NEEDLES = [
    # --- jobs -----------------------------------------------------------
    _n("n_job_shot", "screenshot", "Screenshot 2026-12-15 at 10.04.12",
       "AI Engineering Intern · Acme Labs · Bengaluru. Build agents with Python, LangGraph and n8n.",
       4, colours=("purple", "white")),
    _n("n_job_data", "bookmark", "Data Analyst Intern — Globex Finance, Pune",
       "Six-month internship. SQL, Excel dashboards and Power BI reports for the risk team.", 16),
    _n("n_job_design", "history", "Product Design Internship at Initech (remote)",
       "Figma prototypes, user interviews and usability testing. Stipend ₹25,000 a month.", 6),
    # --- documents ------------------------------------------------------
    _n("n_regression_pdf", "file", "regression_housing_example.pdf",
       "Multiple linear regression predicts house prices from area, bedrooms and location.",
       60, location="page 2", parent="n_regression"),
    _n("n_visa_doc", "file", "travel_checklist.docx",
       "Schengen visa appointment on 14 January. Bring passport photos, bank statements, hotel booking.",
       9, location="paragraphs 1–3", parent="n_visa"),
    _n("n_invoice_doc", "file", "invoice_INV-20931.pdf",
       "Invoice INV-20931 from Northwind Supplies. Total due ₹18,450 by 31 December.",
       12, location="page 1", parent="n_invoice"),
    _n("n_invoice_cloud", "file", "invoice_DO-7781.pdf",
       "DigitalOcean invoice DO-7781 for December: two droplets and a managed database, $48.00.",
       2, location="page 1", parent="n_invoice2"),
    _n("n_invoice_rent", "file", "rent_receipt_november.pdf",
       "Rent receipt for November. Paid ₹22,000 to the landlord, flat 4B, Koramangala.",
       25, location="page 1", parent="n_invoice3"),
    _n("n_lease_doc", "file", "rental_agreement_2026.docx",
       "Leave and licence agreement for 11 months. Security deposit two months' rent, notice period one month.",
       200, location="clause 4", parent="n_lease"),
    _n("n_thesis_pdf", "file", "thesis_chapter3_methods.pdf",
       "We fine-tune a transformer on 12,000 labelled tweets and report macro F1 on a held-out set.",
       40, location="page 14", parent="n_thesis"),
    _n("n_meeting_txt", "file", "standup_notes_dec16.txt",
       "Standup: Priya blocked on the login bug, Rahul ships the onboarding screens Friday, demo moved to Monday.",
       3, parent="n_meeting"),
    _n("n_resume_doc", "file", "resume_v7_final.docx",
       "Skills: Python, FastAPI, PostgreSQL, Docker. Projects: FindThat personal search engine.",
       14, location="paragraphs 4–6", parent="n_resume"),
    # --- browsing -------------------------------------------------------
    _n("n_hackathon_hist", "history", "Build for Bharat Hackathon — ₹50,000 prize pool",
       "", 3, ref="https://hack.example/build-for-bharat"),
    _n("n_kafka_hist", "history", "Exactly-once delivery in Apache Kafka",
       "Idempotent producers and transactions give exactly-once semantics.", 30,
       ref="https://blog.example/kafka-exactly-once"),
    _n("n_rust_hist", "history", "Understanding ownership and borrowing in Rust",
       "Each value has one owner; references borrow it without taking ownership.", 8),
    _n("n_laptop_hist", "history", "Lenovo ThinkPad X1 Carbon Gen 12 review",
       "Battery lasts eleven hours, great keyboard, the webcam is only 1080p.", 5),
    _n("n_flight_hist", "history", "Flights Bengaluru to Paris, 2 February — 3 options",
       "Air France via Mumbai ₹61,200 · Lufthansa via Frankfurt ₹58,900.", 7),
    _n("n_postgres_hist", "history", "How Postgres indexes work: B-tree, GIN and BRIN",
       "When to use a GIN index for full-text search and JSONB.", 50),
    _n("n_tax_hist", "history", "New vs old income tax regime calculator FY 2026-27",
       "Compare deductions under 80C and the standard deduction.", 21),
    _n("n_movie_hist", "history", "Dune: Part Three — showtimes near Indiranagar",
       "IMAX 7:30 pm, Saturday.", 1),
    # --- bookmarks ------------------------------------------------------
    _n("n_figma_bm", "bookmark", "Brutalist portfolio inspiration",
       "Bold typography, raw grids and monochrome layouts for personal websites.", 20,
       ref="https://designs.example/brutalist"),
    _n("n_gym_bm", "bookmark", "Couch to 5K running plan",
       "Nine-week beginner running schedule, three sessions a week.", 45,
       ref="https://fit.example/c25k"),
    _n("n_hotel_bm", "bookmark", "Hotel Le Marais — Paris, 3 nights",
       "Boutique hotel near the Seine, free cancellation until 25 January.", 7),
    _n("n_course_bm", "bookmark", "Andrej Karpathy — Neural Networks: Zero to Hero",
       "Build GPT from scratch, backpropagation and makemore lectures.", 90),
    _n("n_sourdough_bm", "bookmark", "Beginner sourdough bread",
       "Feed the starter, autolyse, stretch and fold, overnight cold proof.", 33),
    _n("n_shortcuts_bm", "bookmark", "VS Code keyboard shortcuts cheat sheet",
       "Multi-cursor, command palette, go to symbol and quick open.", 70),
    _n("n_plants_bm", "bookmark", "Caring for a monstera indoors",
       "Bright indirect light, water when the top soil is dry, wipe the leaves.", 120),
    # --- screenshots ----------------------------------------------------
    _n("n_recipe_shot", "screenshot", "Screenshot 2026-12-18 at 21.30.00",
       "Paneer butter masala: tomatoes, cashews, butter, kasuri methi. Cook 25 minutes.",
       0.5, colours=("orange",)),
    _n("n_dal_shot", "screenshot", "Screenshot 2026-12-10 at 19.12.44",
       "Dal tadka: toor dal, ghee, cumin, garlic, red chilli. Pressure cook three whistles.",
       9, colours=("yellow",)),
    _n("n_react_shot", "screenshot", "Screenshot 2026-12-17 at 16.20.41",
       "Error: Hydration failed because the initial UI does not match what was rendered on the server. Next.js",
       2, colours=("red", "black")),
    _n("n_python_err_shot", "screenshot", "Screenshot 2026-12-12 at 11.02.09",
       "Traceback: ModuleNotFoundError: No module named 'langchain_community'. pip install langchain-community",
       7, colours=("black", "green")),
    _n("n_boarding_shot", "screenshot", "Screenshot 2026-12-14 at 06.40.00",
       "Boarding pass · IndiGo 6E 512 · BLR → DEL · Gate 23 · Seat 14C · Boarding 07:10",
       5, colours=("blue", "white")),
    _n("n_upi_shot", "screenshot", "Screenshot 2026-12-16 at 13.05.27",
       "Payment successful · ₹1,240 paid to Meghana Foods via UPI · Ref 4301 9982 1123",
       3, colours=("green", "white")),
    _n("n_chart_shot", "screenshot", "Screenshot 2026-12-03 at 15.47.10",
       "Monthly active users grew from 1,200 to 4,800 between July and November. Retention 38%.",
       16, colours=("blue",)),
    _n("n_chat_shot", "screenshot", "Screenshot 2026-12-18 at 09.15.51",
       "Ananya: the client wants the logo bigger and the pitch deck by Thursday evening",
       1, colours=("green",)),
    _n("n_wifi_shot", "screenshot", "Screenshot 2026-11-20 at 18.00.03",
       "Network: Cafe_Third_Wave · Password: flatwhite2026", 29, colours=("white",)),
]

QUERIES: list[tuple[str, set[str], str]] = [
    # jobs
    ("AI internship screenshot I saw last week mentioning Python and LangGraph", {"n_job_shot"}, "time"),
    ("job building agents with langgraph", {"n_job_shot"}, "exact"),
    ("that purple job post", {"n_job_shot"}, "source"),
    ("data analyst internship pune", {"n_job_data"}, "exact"),
    ("internship with power bi dashboards", {"n_job_data"}, "exact"),
    ("bookmarked finance internship", {"n_job_data"}, "source"),
    ("remote product design internship", {"n_job_design"}, "exact"),
    ("ux internship that pays a stipend", {"n_job_design"}, "paraphrase"),
    ("figma internship I looked at this week", {"n_job_design"}, "time"),
    ("internship postings I saved", {"n_job_shot", "n_job_data", "n_job_design"}, "group"),
    # documents
    ("house price prediction pdf", {"n_regression_pdf"}, "source"),
    ("linear regression example", {"n_regression_pdf"}, "exact"),
    ("predicting home values from bedrooms", {"n_regression_pdf"}, "paraphrase"),
    ("what documents do I need for the schengen visa", {"n_visa_doc"}, "exact"),
    ("visa appointment date", {"n_visa_doc"}, "exact"),
    ("checklist for the embassy", {"n_visa_doc"}, "paraphrase"),
    ("INV-20931", {"n_invoice_doc"}, "exact"),
    ("northwind invoice amount", {"n_invoice_doc"}, "exact"),
    ("bill from the supplier due end of december", {"n_invoice_doc"}, "paraphrase"),
    ("digitalocean invoice", {"n_invoice_cloud"}, "exact"),
    ("how much did the servers cost this month", {"n_invoice_cloud"}, "paraphrase"),
    ("droplets bill pdf", {"n_invoice_cloud"}, "source"),
    ("november rent receipt", {"n_invoice_rent"}, "exact"),
    ("proof I paid the landlord", {"n_invoice_rent"}, "paraphrase"),
    ("koramangala flat payment", {"n_invoice_rent"}, "exact"),
    ("my invoices and receipts", {"n_invoice_doc", "n_invoice_cloud", "n_invoice_rent"}, "group"),
    ("rental agreement notice period", {"n_lease_doc"}, "exact"),
    ("how much is the security deposit", {"n_lease_doc"}, "exact"),
    ("leave and licence contract", {"n_lease_doc"}, "exact"),
    ("thesis methods chapter", {"n_thesis_pdf"}, "exact"),
    ("fine tuning transformer on tweets", {"n_thesis_pdf"}, "exact"),
    ("the part of my dissertation about the model training", {"n_thesis_pdf"}, "paraphrase"),
    ("standup notes", {"n_meeting_txt"}, "exact"),
    ("who was blocked on the login bug", {"n_meeting_txt"}, "exact"),
    ("when was the demo moved to", {"n_meeting_txt"}, "exact"),
    ("meeting notes from this week", {"n_meeting_txt"}, "time"),
    ("latest resume", {"n_resume_doc"}, "exact"),
    ("cv with fastapi and postgres", {"n_resume_doc"}, "paraphrase"),
    # browsing
    ("hackathon with 50,000 prize", {"n_hackathon_hist"}, "exact"),
    ("website about a hackathon this week", {"n_hackathon_hist"}, "time"),
    ("coding competition with prize money", {"n_hackathon_hist"}, "paraphrase"),
    ("kafka exactly once", {"n_kafka_hist"}, "exact"),
    ("article on idempotent producers", {"n_kafka_hist"}, "exact"),
    ("message queue delivery guarantees", {"n_kafka_hist"}, "paraphrase"),
    ("rust ownership", {"n_rust_hist"}, "exact"),
    ("borrow checker explanation", {"n_rust_hist"}, "paraphrase"),
    ("rust article from last week", {"n_rust_hist"}, "time"),
    ("thinkpad review", {"n_laptop_hist"}, "exact"),
    ("laptop with eleven hour battery", {"n_laptop_hist"}, "exact"),
    ("notebook computer I was considering buying", {"n_laptop_hist"}, "paraphrase"),
    ("flights to paris", {"n_flight_hist"}, "exact"),
    ("lufthansa via frankfurt price", {"n_flight_hist"}, "exact"),
    ("plane tickets to france", {"n_flight_hist"}, "paraphrase"),
    ("postgres gin index", {"n_postgres_hist"}, "exact"),
    ("database index types", {"n_postgres_hist"}, "paraphrase"),
    ("income tax regime calculator", {"n_tax_hist"}, "exact"),
    ("80c deductions", {"n_tax_hist"}, "exact"),
    ("which tax option saves more money", {"n_tax_hist"}, "paraphrase"),
    ("dune showtimes", {"n_movie_hist"}, "exact"),
    ("movie tickets I looked at yesterday", {"n_movie_hist"}, "time"),
    ("imax film this saturday", {"n_movie_hist"}, "exact"),
    # bookmarks
    ("portfolio design inspiration bookmark", {"n_figma_bm"}, "source"),
    ("monochrome personal website layouts", {"n_figma_bm"}, "exact"),
    ("raw minimalist web design ideas", {"n_figma_bm"}, "paraphrase"),
    ("beginner running plan", {"n_gym_bm"}, "exact"),
    ("couch to 5k", {"n_gym_bm"}, "exact"),
    ("how to start jogging", {"n_gym_bm"}, "paraphrase"),
    ("hotel in paris", {"n_hotel_bm"}, "exact"),
    ("boutique hotel free cancellation", {"n_hotel_bm"}, "exact"),
    ("where we are staying in france", {"n_hotel_bm"}, "paraphrase"),
    ("paris trip plans", {"n_hotel_bm", "n_flight_hist"}, "group"),
    ("karpathy zero to hero", {"n_course_bm"}, "exact"),
    ("build gpt from scratch lectures", {"n_course_bm"}, "exact"),
    ("deep learning video course", {"n_course_bm"}, "paraphrase"),
    ("sourdough bread", {"n_sourdough_bm"}, "exact"),
    ("stretch and fold overnight proof", {"n_sourdough_bm"}, "exact"),
    ("how to bake bread with a starter", {"n_sourdough_bm"}, "exact"),
    ("vs code shortcuts", {"n_shortcuts_bm"}, "exact"),
    ("multi cursor editor tricks", {"n_shortcuts_bm"}, "exact"),
    ("monstera care", {"n_plants_bm"}, "exact"),
    ("how often to water my houseplant", {"n_plants_bm"}, "paraphrase"),
    # screenshots
    ("paneer recipe screenshot from yesterday", {"n_recipe_shot"}, "time"),
    ("curry with cashews", {"n_recipe_shot"}, "exact"),
    ("orange recipe screenshot", {"n_recipe_shot"}, "source"),
    ("dal tadka recipe", {"n_dal_shot"}, "exact"),
    ("lentils with ghee and cumin", {"n_dal_shot"}, "paraphrase"),
    ("pressure cooker whistles", {"n_dal_shot"}, "exact"),
    ("recipes I screenshotted", {"n_recipe_shot", "n_dal_shot"}, "group"),
    ("hydration error screenshot", {"n_react_shot"}, "source"),
    ("next.js server render mismatch", {"n_react_shot"}, "paraphrase"),
    ("red error screenshot", {"n_react_shot"}, "source"),
    ("modulenotfounderror langchain community", {"n_python_err_shot"}, "exact"),
    ("python import error screenshot", {"n_python_err_shot"}, "source"),
    ("missing package error", {"n_python_err_shot"}, "paraphrase"),
    ("error screenshots", {"n_react_shot", "n_python_err_shot"}, "group"),
    ("boarding pass", {"n_boarding_shot"}, "exact"),
    ("what seat was I on the delhi flight", {"n_boarding_shot"}, "exact"),
    ("indigo gate number", {"n_boarding_shot"}, "exact"),
    ("upi payment to meghana foods", {"n_upi_shot"}, "exact"),
    ("how much did I pay for lunch", {"n_upi_shot"}, "paraphrase"),
    ("payment successful screenshot", {"n_upi_shot"}, "source"),
    ("monthly active users chart", {"n_chart_shot"}, "exact"),
    ("retention numbers screenshot", {"n_chart_shot"}, "source"),
    ("user growth graph from earlier this month", {"n_chart_shot"}, "paraphrase"),
    ("client wants the logo bigger", {"n_chat_shot"}, "exact"),
    ("when is the pitch deck due", {"n_chat_shot"}, "exact"),
    ("message from ananya yesterday", {"n_chat_shot"}, "time"),
    ("cafe wifi password", {"n_wifi_shot"}, "exact"),
    ("third wave network", {"n_wifi_shot"}, "exact"),
    ("internet login at the coffee shop", {"n_wifi_shot"}, "paraphrase"),
]

# Nothing in the corpus answers these, and the filler avoids their topics:
# the right result is an empty page, not ten weak guesses.
NO_ANSWER = [
    "xylophone repair manual",
    "what is the capital of peru",
    "my dentist appointment",
    "knitting pattern for a scarf",
    "how to fix a leaking tap",
    "volcano eruption in iceland",
    "chess opening theory",
    "piano sheet music",
    "car insurance renewal",
    "wedding invitation card",
    "astronomy telescope buying guide",
    "growing sunflowers on a balcony",
    "submarine documentary",
    "parking ticket fine",
    "guinea pig diet",
]

# Photos without any text, found only through the local image model. They
# are not in the repository (licences): pass a folder with these files to
# `bench.py --photos DIR` (any coffee / latte / cat photos will do).
PHOTOS = {
    "coffee_cup.jpg": ("n_photo_coffee", 6),
    "coffee_latte.jpg": ("n_photo_latte", 40),
    "cats.png": ("n_photo_cats", 15),
}
PHOTO_QUERIES: list[tuple[str, set[str], str]] = [
    ("I have an image with coffee on it", {"n_photo_coffee", "n_photo_latte"}, "photo"),
    ("photo of a cup of espresso", {"n_photo_coffee"}, "photo"),
    ("latte picture", {"n_photo_latte"}, "photo"),
    ("picture of cats sleeping", {"n_photo_cats"}, "photo"),
    ("coffee photo from last week", {"n_photo_coffee"}, "photo"),
]
