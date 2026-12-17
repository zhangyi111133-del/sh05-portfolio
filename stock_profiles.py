# -*- coding: utf-8 -*-
"""Short business profiles for the Snapshot page.

Each entry is a one-sentence description of the core business, not a price
view or investment recommendation. Unknown tickers fall back to an empty
profile and are labelled as unavailable on the page.
"""
from stock_library import COMMON_US_STOCKS

STOCK_PROFILES: dict = {
    # Technology
    "AAPL": "Global consumer-electronics group built around iPhone, Mac and iPad, with services and wearables layered on top",
    "MSFT": "Software and cloud group spanning Windows, Office, Azure and gaming",
    "GOOGL": "Search and advertising leader that also owns YouTube, Android and Google Cloud",
    "AMZN": "Global e-commerce and cloud group; AWS, logistics and digital advertising sit beside the retail marketplace",
    "NVDA": "AI and graphics-chip designer whose GPUs serve data centres, gaming and autonomous driving",
    "META": "Social-platform group behind Facebook, Instagram and WhatsApp; advertising supplies most revenue",
    "TSLA": "Electric-vehicle group that also sells energy storage, solar products and driver-assistance software",
    "NFLX": "Global streaming-video platform with a subscription-led business model",
    "AMD": "CPU and GPU supplier covering data centres, PCs and game consoles",
    "INTC": "Legacy PC and data-centre CPU group moving into foundry and AI chips",
    "AVGO": "Semiconductor and infrastructure-software group spanning wireless chips, data-centre silicon and VMware",
    "ORCL": "Enterprise database and cloud-software group built around Oracle Database and cloud infrastructure",
    "CRM": "Customer-relationship-management software leader built on the Salesforce cloud platform",
    "QCOM": "Mobile-communications chip group behind Snapdragon platforms and patent licensing",
    "TXN": "Analog-chip supplier serving industrial, automotive and consumer-electronics markets",
    "MU": "Memory-chip manufacturer supplying DRAM and NAND products",
    "CSCO": "Networking and security group covering routing, switching, data-centre networking and cybersecurity",
    "IBM": "Enterprise IT services and software group focused on hybrid cloud and enterprise AI consulting",
    "DELL": "PC and server manufacturer spanning enterprise infrastructure and client devices",
    "SMCI": "AI-server and cooling-solution supplier focused on high-density data-centre systems",
    "ARM": "Semiconductor IP licensor whose architecture underpins most mobile chips",
    "TSM": "The world's largest contract chipmaker, producing advanced silicon for Apple, NVIDIA and others",
    "PLTR": "Data-analytics platform used by governments and large enterprises for decision-making",
    "SNOW": "Cloud data-warehouse platform providing enterprise data-lake and analytics services",
    "UBER": "Ride-hailing and delivery platform combining Uber and Uber Eats",
    "SHOP": "E-commerce SaaS group helping merchants build online stores and payment flows",
    "PANW": "Enterprise cybersecurity group covering firewalls, cloud security and threat detection",
    "PYPL": "Global digital-payments platform for online checkout and merchant payments",
    # Consumer
    "WMT": "Global retailer combining Walmart stores, e-commerce and Sam's Club membership",
    "COST": "Membership warehouse retailer built on membership fees and low-price bulk goods",
    "KO": "Global beverage group anchored by Coca-Cola and a broad portfolio of drink brands",
    "PEP": "Food-and-beverage group spanning Pepsi, Lay's snacks and Quaker",
    "MCD": "Global quick-service restaurant chain built on burgers, fries and franchising",
    "NKE": "Sports footwear and apparel group behind Nike and Jordan",
    "SBUX": "Global coffee chain combining brewed coffee, membership and digital operations",
    "DIS": "Entertainment group spanning Disney parks, film and television, and streaming",
    "TGT": "US discount retailer combining department-store ranges and owned brands",
    "HD": "US home-improvement retailer built around The Home Depot chain",
    "LOW": "US home-improvement retailer built around Lowe's stores",
    "LULU": "Premium athletic and yoga apparel brand",
    "CMG": "Mexican-inspired fast-casual chain serving made-to-order food",
    "PG": "Global household and personal-care group behind Pampers, Head & Shoulders and Gillette",
    "MAR": "Global hotel group operating the Marriott family of brands",
    # Financials
    "JPM": "One of the largest US banks, spanning investment banking, retail banking and asset management",
    "BAC": "US banking group spanning retail banking, investment banking and wealth management",
    "V": "Global card-network operator earning fees on Visa payment volumes",
    "MA": "Global card-network operator earning fees on Mastercard payment volumes",
    "GS": "Investment bank spanning trading, advisory and asset management",
    "MS": "Investment bank spanning wealth management and institutional securities",
    "AXP": "Card issuer and payments group built on American Express and annual-fee products",
    "SCHW": "US discount broker spanning retail brokerage and wealth management",
    "BLK": "Global asset manager behind iShares ETFs and active strategies",
    "C": "Global diversified bank operating across consumer, institutional and wealth businesses",
    "WFC": "US retail-banking group with consumer and commercial franchises",
    # Healthcare
    "JNJ": "Global healthcare group spanning pharmaceuticals, medical devices and consumer health",
    "PFE": "Global pharmaceutical group focused on vaccines and innovative medicines",
    "MRK": "Global pharmaceutical group spanning oncology, vaccines and chronic-care medicines",
    "LLY": "Innovative-medicine group known for diabetes and obesity treatments",
    "UNH": "US health-insurance and services group spanning insurance and care networks",
    "ABBV": "Pharmaceutical group spanning immunology, oncology and neuroscience",
    "TMO": "Scientific-instrument and reagent supplier serving life-science and laboratory markets",
    "MDT": "Global medical-device group spanning cardiovascular, spinal and diabetes products",
    "BMY": "Pharmaceutical group focused on immuno-oncology and blood disorders",
    # Industrials & Energy
    "BA": "Global aerospace group spanning commercial aircraft, defence and space",
    "CAT": "Construction and mining-equipment manufacturer",
    "GE": "Industrial group spanning aircraft engines, power and medical imaging, now being split",
    "XOM": "Global oil group spanning upstream exploration, refining and chemicals",
    "CVX": "Global integrated oil and gas group",
    "COP": "Large US independent oil and gas producer focused on shale and offshore assets",
    "SLB": "Global oilfield-services group providing technical services and digital oilfield tools",
    "HON": "Industrial-technology group spanning aerospace, automation and materials",
    "LMT": "Defence group spanning military aircraft such as the F-35 and missile systems",
    "RTX": "Defence and aerospace group spanning missiles, Pratt & Whitney engines and Collins avionics",
    "UNP": "One of the largest US freight-rail operators",
    "UPS": "Global logistics group spanning parcel delivery and supply-chain services",
    "MMM": "Diversified industrial group spanning tapes, protective products and medical materials",
    # Communication
    "VZ": "US telecom operator spanning mobile, broadband and enterprise connectivity",
    "T": "US telecom operator spanning AT&T mobility and broadband after the WarnerMedia separation",
    "CMCSA": "US cable and broadband group spanning Comcast and NBCUniversal",
    # China ADRs
    "BABA": "Chinese e-commerce and cloud group behind Taobao, Tmall and Alibaba Cloud",
    "PDD": "Chinese e-commerce platform combining Pinduoduo and overseas Temu",
    "JD": "Chinese e-commerce group built on first-party retail and its own logistics network",
    "BIDU": "Chinese search and AI group spanning Baidu Search and Apollo autonomous driving",
    "TME": "Chinese online-music group behind QQ Music, Kugou and Kuwo",
    "BILI": "Chinese video-community platform combining content and games",
    "ZTO": "Chinese express-delivery group built on the ZTO network",
    "YUMC": "Operator of KFC and Pizza Hut in China",
    "NIO": "Chinese smart-EV group with battery-swapping and a service ecosystem",
    # Crypto & Fintech
    "COIN": "US crypto exchange spanning trading and custody",
    "MSTR": "Enterprise-software company also known for its bitcoin-holding strategy",
    "SQ": "Fintech group spanning Block payments and Cash App",
    # ETFs
    "SPY": "S&P 500 index ETF and one of the largest funds globally",
    "QQQ": "Nasdaq-100 ETF tracking the index's large technology names",
    "VOO": "Low-cost Vanguard S&P 500 ETF",
    "VTI": "Vanguard total US market ETF covering large, mid and small caps",
    "DIA": "Dow Jones Industrial Average ETF tracking 30 blue-chip stocks",
    "IWM": "Russell 2000 ETF tracking US small caps",
    "VXUS": "International ex-US ETF covering developed and emerging markets",
    "EEM": "Emerging-markets equity ETF",
    "XLK": "S&P 500 technology-sector ETF",
    "XLE": "S&P 500 energy-sector ETF",
    "XLV": "S&P 500 health-care-sector ETF",
    "XLF": "S&P 500 financial-sector ETF",
    "XLY": "S&P 500 consumer-discretionary ETF",
    "XLP": "S&P 500 consumer-staples ETF",
    "SMH": "Semiconductor ETF concentrated in chip leaders",
    "GLD": "Gold ETF backed by physical gold",
    "SLV": "Silver ETF backed by physical silver",
    "USO": "Crude-oil ETF tracking WTI futures",
    "TLT": "US long-duration Treasury ETF (20+ years), sensitive to rates",
    "IEF": "US intermediate Treasury ETF (7-10 years)",
    "SHY": "US short Treasury ETF (1-3 years)",
    "LQD": "Investment-grade corporate-bond ETF",
    "HYG": "High-yield corporate-bond ETF",
    "VNQ": "US real-estate ETF covering REITs and property stocks",
    "ARKK": "Innovation-themed ETF concentrated in disruptive growth companies",
    "XLU": "Utilities-sector ETF with defensive, dividend-heavy exposure",
}


def get_profile(code: str) -> str:
    """Return a one-sentence business profile, or an empty string when unavailable."""
    code = (code or "").strip().upper()
    return STOCK_PROFILES.get(code, "")


def stock_type_of(code: str) -> str:
    """Return the asset type from the library, or an empty string for unknown tickers."""
    code = (code or "").strip().upper()
    for s in COMMON_US_STOCKS:
        if s["code"] == code:
            return s["type"]
    return ""


ETF_CODES = frozenset({
    "SPY", "QQQ", "VOO", "VTI", "DIA", "IWM", "VXUS", "EEM",
    "XLK", "XLE", "XLV", "XLF", "XLY", "XLP", "SMH",
    "GLD", "SLV", "USO", "TLT", "IEF", "SHY", "LQD", "HYG", "VNQ",
    "ARKK", "XLU",
})


def fallback_stock_type(code: str) -> str:
    """Fallback type for tickers outside the library: ETF or Stock."""
    code = (code or "").strip().upper()
    return "ETF" if code in ETF_CODES else "Stock"


def stock_type_or_fallback(code: str) -> str:
    """Display type: library type first, then the ETF fallback list."""
    return stock_type_of(code) or fallback_stock_type(code)
