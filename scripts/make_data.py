"""Deterministic generator for data/seed_customers.json and data/history_deals.csv."""

from __future__ import annotations

import csv
import json
import math
import random
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import get_history_deals_path, get_seed_customers_path


def _build_customers() -> list[dict[str, Any]]:
    raw_customers: list[dict[str, Any]] = [
        {
            "id": 1,
            "name": "Rakesh Sharma",
            "company": "Acme Traders",
            "domain": "acmetraders.in",
            "email": "rakesh@acmetraders.in",
            "phone": "+91-98110-44210",
            "city": "Delhi",
            "industry": "trading",
            "employees": 12,
            "revenue_inr": 28000000,
            "seniority": "owner",
            "title": "Managing Partner",
            "owner_rep": "Priya",
            "source": "field_visit",
            "founded": 2016,
            "tech": ["Tally Prime", "WhatsApp Business", "IndiaMART"],
            "signals": ["Expanding NCR warehouse team", "Hiring 2 store supervisors"],
            "description": "Wholesale electrical and hardware distributor serving 180+ retailers across Delhi NCR.",
            "initial_deal": {
                "title": "Attendance & Timesheet Plan",
                "stage": "qualified",
                "amount": 15000,
                "competitor": None,
                "touches": 2,
                "reply_latency_hours": 4.5,
                "decision_maker": 1,
                "next_step": "Share commercial proposal",
                "last_note": "Rakesh confirmed need for attendance and leave tracking for 8 warehouse staff.",
            },
            "initial_notes": [
                {
                    "rep": "Priya",
                    "body": "Visited Okhla godown and met Rakesh Sharma. Attendance is still on a paper register; 8 warehouse staff, no leave tracking.",
                    "transcript": "Met Rakesh at Okhla office, they mark attendance on paper and have no leave records.",
                },
                {
                    "rep": "Priya",
                    "body": "Completed short mobile demo with Rakesh. He liked automatic attendance with shift times and monthly reports.",
                    "transcript": "Did a quick 15 minute demo for Rakesh, he liked the automatic attendance and monthly reports.",
                },
            ],
        },
        {
            "id": 2,
            "name": "Rakesh Kumar",
            "company": "Balaji Hardware",
            "domain": "balajihardware.co.in",
            "email": "rakesh.k@balajihardware.co.in",
            "phone": "+91-98290-11823",
            "city": "Jaipur",
            "industry": "trading",
            "employees": 18,
            "revenue_inr": 35000000,
            "seniority": "owner",
            "title": "Proprietor",
            "owner_rep": "Priya",
            "source": "trade_show",
            "founded": 2014,
            "tech": ["Vyapar", "WhatsApp Business"],
            "signals": ["Opened second warehouse in Sitapura"],
            "description": "Regional distributor of industrial fasteners, tools, and plumbing fittings in Rajasthan.",
            "initial_deal": {
                "title": "Starter Distributor Pack",
                "stage": "contacted",
                "amount": 18000,
                "competitor": None,
                "touches": 1,
                "reply_latency_hours": 11.0,
                "decision_maker": 1,
                "next_step": "Book discovery call",
                "last_note": "Met at Jaipur hardware expo; requested brochure.",
            },
        },
        {
            "id": 3,
            "name": "Meera Iyer",
            "company": "Lumina Interiors",
            "domain": "luminainteriors.in",
            "email": "meera@luminainteriors.in",
            "phone": "+91-98450-77231",
            "city": "Bengaluru",
            "industry": "interior_design",
            "employees": 40,
            "revenue_inr": 64000000,
            "seniority": "owner",
            "title": "Founder & Principal Architect",
            "owner_rep": "Priya",
            "source": "referral",
            "founded": 2018,
            "tech": ["Shopify", "Zoho Books", "Google Workspace"],
            "signals": ["Hiring 3 project sales consultants", "Launched modular kitchen studio in Indiranagar"],
            "description": "Turnkey commercial and residential interior design studio operating across Bengaluru and Mysuru.",
            "initial_deal": {
                "title": "Studio CRM Annual Plan",
                "stage": "proposal",
                "amount": 15000,
                "competitor": None,
                "touches": 2,
                "reply_latency_hours": 3.5,
                "decision_maker": 1,
                "next_step": "Review site-visit workflow",
                "last_note": "Sent 15-seat annual proposal after showroom walkthrough.",
            },
        },
        {
            "id": 4,
            "name": "S. Kumar",
            "company": "Kumar & Sons",
            "domain": "kumarandsons.in",
            "email": "skumar@kumarandsons.in",
            "phone": "+91-98422-33901",
            "city": "Coimbatore",
            "industry": "manufacturing",
            "employees": 120,
            "revenue_inr": 185000000,
            "seniority": "director",
            "title": "Director - Commercial",
            "owner_rep": "Arjun",
            "source": "inbound",
            "founded": 2005,
            "tech": ["SAP Business One", "Microsoft 365"],
            "signals": ["Evaluating payroll-linked attendance reporting"],
            "description": "Precision pump and motor component manufacturer supplying OEMs across Tamil Nadu and Kerala.",
            "initial_deal": {
                "title": "Enterprise Workforce Monitoring Rollout",
                "stage": "negotiation",
                "amount": 85000,
                "competitor": "Zoho CRM",
                "touches": 5,
                "reply_latency_hours": 22.0,
                "decision_maker": 1,
                "next_step": "IT integration sign-off",
                "last_note": "Negotiating annual billing terms against Zoho bundle.",
            },
        },
        {
            "id": 5,
            "name": "Ananya Deshmukh",
            "company": "Sahyadri Logistics",
            "domain": "sahyadrilogistics.com",
            "email": "ananya@sahyadrilogistics.com",
            "phone": "+91-98220-55109",
            "city": "Pune",
            "industry": "logistics",
            "employees": 65,
            "revenue_inr": 92000000,
            "seniority": "vp",
            "title": "VP Sales & Fleet Partnerships",
            "owner_rep": "Priya",
            "source": "referral",
            "founded": 2017,
            "tech": ["Google Workspace", "Tally Prime", "GPS FleetTrack"],
            "signals": ["Added cold-chain corridor Pune-Mumbai"],
            "description": "B2B regional freight and cold-chain logistics operator serving pharma and food brands.",
            "initial_deal": {
                "title": "Dispatch Team Attendance Suite",
                "stage": "proposal",
                "amount": 42000,
                "competitor": None,
                "touches": 3,
                "reply_latency_hours": 6.0,
                "decision_maker": 1,
                "next_step": "Pilot with 12 Pune reps",
                "last_note": "Ananya approved pilot scope; awaiting finance PO.",
            },
        },
        {
            "id": 6,
            "name": "Ananya Patel",
            "company": "Narmada Packaging",
            "domain": "narmadapack.in",
            "email": "ananya.p@narmadapack.in",
            "phone": "+91-98250-61042",
            "city": "Ahmedabad",
            "industry": "manufacturing",
            "employees": 34,
            "revenue_inr": 48000000,
            "seniority": "owner",
            "title": "Co-Founder",
            "owner_rep": "Arjun",
            "source": "whatsapp",
            "founded": 2019,
            "tech": ["Tally Prime", "IndiaMART"],
            "signals": ["Commissioned corrugated box line"],
            "description": "Custom corrugated and FMCG carton manufacturer serving Gujarat D2C and food exporters.",
            "initial_deal": {
                "title": "Growth Team CRM",
                "stage": "qualified",
                "amount": 24000,
                "competitor": None,
                "touches": 2,
                "reply_latency_hours": 5.5,
                "decision_maker": 1,
                "next_step": "Demo quotation tracking",
                "last_note": "Interested in voice-to-quote follow-ups.",
            },
        },
        {
            "id": 7,
            "name": "Vikram Malhotra",
            "company": "NorthStar Meditech",
            "domain": "northstarmed.in",
            "email": "vikram@northstarmed.in",
            "phone": "+91-98102-88412",
            "city": "Gurugram",
            "industry": "healthcare",
            "employees": 48,
            "revenue_inr": 110000000,
            "seniority": "director",
            "title": "Sales Director",
            "owner_rep": "Priya",
            "source": "inbound",
            "founded": 2015,
            "tech": ["Zoho Books", "HubSpot Free"],
            "signals": ["Hiring 5 hospital territory reps"],
            "description": "Diagnostic equipment and clinic consumables distributor covering North India hospitals.",
            "initial_deal": {
                "title": "Clinic Staff Tracking Suite",
                "stage": "negotiation",
                "amount": 54000,
                "competitor": "Freshsales",
                "touches": 3,
                "reply_latency_hours": 7.5,
                "decision_maker": 1,
                "next_step": "Finalize annual discount",
                "last_note": "Vikram wants quick hospital visit summaries after doctor calls.",
            },
        },
        {
            "id": 8,
            "name": "Harish Nair",
            "company": "Malabar Spice Exports",
            "domain": "malabarspice.in",
            "email": "harish@malabarspice.in",
            "phone": "+91-98470-29115",
            "city": "Kochi",
            "industry": "food_processing",
            "employees": 90,
            "revenue_inr": 145000000,
            "seniority": "manager",
            "title": "National Sales Manager",
            "owner_rep": "Arjun",
            "source": "trade_show",
            "founded": 2011,
            "tech": ["Odoo Community", "Tally Prime"],
            "signals": ["Expanding HoReCa distribution"],
            "description": "Processor and B2B supplier of bulk spices, oleoresins, and private-label seasonings.",
            "initial_deal": {
                "title": "Shift Attendance & Productivity Suite",
                "stage": "contacted",
                "amount": 65000,
                "competitor": "LeadSquared",
                "touches": 4,
                "reply_latency_hours": 38.0,
                "decision_maker": 0,
                "next_step": "Get MD join next call",
                "last_note": "Harish likes it but needs MD budget sign-off.",
            },
        },
        {
            "id": 9,
            "name": "Deepak अग्रवाल (Deepak Agarwal)",
            "company": "Shreeji Steel & Tubes",
            "domain": "shreejisteel.in",
            "email": "deepak@shreejisteel.in",
            "phone": "+91-98300-41209",
            "city": "Kolkata",
            "industry": "trading",
            "employees": 25,
            "revenue_inr": 76000000,
            "seniority": "owner",
            "title": "Managing Partner",
            "owner_rep": "Priya",
            "source": "field_visit",
            "founded": 2013,
            "tech": ["Tally Prime", "WhatsApp Business"],
            "signals": ["Adding structural pipe depot in Howrah"],
            "description": "B2B steel pipes and structural stockist supplying fabrication contractors in East India.",
            "initial_deal": {
                "title": "Warehouse Timesheet & Activity Tracker",
                "stage": "proposal",
                "amount": 22000,
                "competitor": None,
                "touches": 2,
                "reply_latency_hours": 5.0,
                "decision_maker": 1,
                "next_step": "Walk partner through mobile UI",
                "last_note": "Very keen on automatic attendance and shift reports.",
            },
        },
        {
            "id": 10,
            "name": "Kavita Reddy",
            "company": "Deccan CloudWorks",
            "domain": "deccancloud.io",
            "email": "kavita@deccancloud.io",
            "phone": "+91-98490-65320",
            "city": "Hyderabad",
            "industry": "it_services",
            "employees": 55,
            "revenue_inr": 88000000,
            "seniority": "vp",
            "title": "VP Growth",
            "owner_rep": "Arjun",
            "source": "inbound",
            "founded": 2020,
            "tech": ["Google Workspace", "Slack", "Notion"],
            "signals": ["Scaling SMB ERP implementation practice"],
            "description": "Managed cloud and Odoo implementation partner serving mid-market manufacturers.",
            "initial_deal": {
                "title": "Remote Team Monitoring License",
                "stage": "qualified",
                "amount": 36000,
                "competitor": None,
                "touches": 2,
                "reply_latency_hours": 4.0,
                "decision_maker": 1,
                "next_step": "Technical webhook review",
                "last_note": "Evaluating for 10 remote delivery and support staff.",
            },
        },
        {
            "id": 11,
            "name": "Rohit Joshi",
            "company": "Malwa Agro Inputs",
            "domain": "malwaagro.in",
            "email": "rohit@malwaagro.in",
            "phone": "+91-98260-71984",
            "city": "Indore",
            "industry": "retail",
            "employees": 160,
            "revenue_inr": 210000000,
            "seniority": "manager",
            "title": "Regional Operations Manager",
            "owner_rep": "Priya",
            "source": "field_visit",
            "founded": 2009,
            "tech": ["Busy Accounting", "Excel"],
            "signals": ["Seasonal kharif dealer push"],
            "description": "Multi-district agri-input and drip irrigation retail chain across Madhya Pradesh.",
            "initial_deal": {
                "title": "Field Staff Attendance & GPS Tracker",
                "stage": "new",
                "amount": 115000,
                "competitor": "LeadSquared",
                "touches": 6,
                "reply_latency_hours": 46.0,
                "decision_maker": 0,
                "next_step": "Identify procurement head",
                "last_note": "Slow responses from regional ops team.",
            },
        },
        {
            "id": 12,
            "name": "Farhan Shaikh",
            "company": "Konkan ColdChain",
            "domain": "konkancoldchain.in",
            "email": "farhan@konkancoldchain.in",
            "phone": "+91-98201-99341",
            "city": "Mumbai",
            "industry": "logistics",
            "employees": 42,
            "revenue_inr": 79000000,
            "seniority": "owner",
            "title": "Founder",
            "owner_rep": "Priya",
            "source": "referral",
            "founded": 2018,
            "tech": ["Shopify", "Zoho Books", "WhatsApp Business"],
            "signals": ["Signed 4 quick-commerce dark store contracts"],
            "description": "Temperature-controlled urban distribution fleet serving Mumbai and Navi Mumbai.",
            "initial_deal": {
                "title": "Driver Shift & Timesheet Plan",
                "stage": "negotiation",
                "amount": 32000,
                "competitor": None,
                "touches": 2,
                "reply_latency_hours": 3.0,
                "decision_maker": 1,
                "next_step": "Send invoice for annual plan",
                "last_note": "Verbal yes on 32k annual tier; confirming GST details.",
            },
        },
        {
            "id": 13,
            "name": "Neha Bansal",
            "company": "Bansal TexMart",
            "domain": "bansaltexmart.com",
            "email": "neha@bansaltexmart.com",
            "phone": "+91-98251-33018",
            "city": "Surat",
            "industry": "retail",
            "employees": 28,
            "revenue_inr": 54000000,
            "seniority": "owner",
            "title": "Partner",
            "owner_rep": "Arjun",
            "source": "whatsapp",
            "founded": 2017,
            "tech": ["Shopify", "Tally Prime"],
            "signals": ["Launching B2B wholesale catalogue"],
            "description": "Wholesale synthetic and ethnic fabric supplier serving boutique retailers nationwide.",
            "initial_deal": {
                "title": "Retail Counter Staff Attendance Plan",
                "stage": "contacted",
                "amount": 19500,
                "competitor": "Interakt",
                "touches": 3,
                "reply_latency_hours": 18.0,
                "decision_maker": 1,
                "next_step": "Share textile case study",
                "last_note": "Comparing WhatsApp tools vs voice CRM.",
            },
        },
        {
            "id": 14,
            "name": "Siddharth Menon",
            "company": "coromandel-equip.in",
            "domain": "coromandelequip.in",
            "email": "siddharth@coromandelequip.in",
            "phone": "+91-98400-51277",
            "city": "Chennai",
            "industry": "manufacturing",
            "employees": 210,
            "revenue_inr": 310000000,
            "seniority": "junior",
            "title": "Sales Coordinator",
            "owner_rep": "Arjun",
            "source": "inbound",
            "founded": 2003,
            "tech": ["Oracle NetSuite", "Microsoft Teams"],
            "signals": ["Long procurement cycle"],
            "description": "Industrial crane and material-handling equipment manufacturer in Ambattur.",
            "initial_deal": {
                "title": "National Service Team Monitoring Suite",
                "stage": "new",
                "amount": 165000,
                "competitor": "Salesforce",
                "touches": 5,
                "reply_latency_hours": 52.0,
                "decision_maker": 0,
                "next_step": "Request intro to VP Sales",
                "last_note": "Coordinator collecting vendor comparison matrix.",
            },
        },
        {
            "id": 15,
            "name": "Pooja Kulkarni",
            "company": "Aura Workspace Studio",
            "domain": "auraworkspace.in",
            "email": "pooja@auraworkspace.in",
            "phone": "+91-98230-19844",
            "city": "Pune",
            "industry": "interior_design",
            "employees": 22,
            "revenue_inr": 39000000,
            "seniority": "owner",
            "title": "Principal Designer",
            "owner_rep": "Priya",
            "source": "referral",
            "founded": 2019,
            "tech": ["Google Workspace", "Canva", "Zoho Invoice"],
            "signals": ["Won 2 IT park fit-out contracts"],
            "description": "Commercial office fit-out and acoustic interior specialist in Hinjewadi.",
        },
        {
            "id": 16,
            "name": "Manish Tiwari",
            "company": "Ganga Pharma Distributors",
            "domain": "gangapharma.co.in",
            "email": "manish@gangapharma.co.in",
            "phone": "+91-98390-44512",
            "city": "Lucknow",
            "industry": "healthcare",
            "employees": 36,
            "revenue_inr": 68000000,
            "seniority": "owner",
            "title": "Managing Director",
            "owner_rep": "Priya",
            "source": "field_visit",
            "founded": 2012,
            "tech": ["Marg ERP", "WhatsApp Business"],
            "signals": ["Adding 400 chemist outlets in East UP"],
            "description": "Pharmaceutical wholesale stockist serving retail chemists and nursing homes.",
        },
        {
            "id": 17,
            "name": "Gaurav Chawla",
            "company": "Sutlej Auto Parts",
            "domain": "sutlejautoparts.in",
            "email": "gaurav@sutlejautoparts.in",
            "phone": "+91-98140-78231",
            "city": "Chandigarh",
            "industry": "manufacturing",
            "employees": 75,
            "revenue_inr": 120000000,
            "seniority": "director",
            "title": "Executive Director",
            "owner_rep": "Arjun",
            "source": "trade_show",
            "founded": 2008,
            "tech": ["Tally Prime", "AutoCAD"],
            "signals": ["New tractor aftermarket line"],
            "description": "Aftermarket clutch and brake assembly manufacturer serving North India distributors.",
        },
        {
            "id": 18,
            "name": "Swati Chatterjee",
            "company": "Hooghly Bakehouse Ingredients",
            "domain": "hooghlybake.in",
            "email": "swati@hooghlybake.in",
            "phone": "+91-98310-66729",
            "city": "Kolkata",
            "industry": "food_processing",
            "employees": 29,
            "revenue_inr": 44000000,
            "seniority": "owner",
            "title": "Founder",
            "owner_rep": "Priya",
            "source": "whatsapp",
            "founded": 2020,
            "tech": ["Shopify", "Tally Prime"],
            "signals": ["Supplying 250+ artisanal bakeries"],
            "description": "B2B bakery premix, cocoa, and specialty dairy supplier across Eastern India.",
        },
        {
            "id": 19,
            "name": "Arvind Subramanian",
            "company": "Cauvery Electricals",
            "domain": "cauveryelectricals.in",
            "email": "arvind@cauveryelectricals.in",
            "phone": "+91-98410-22098",
            "city": "Chennai",
            "industry": "trading",
            "employees": 19,
            "revenue_inr": 41000000,
            "seniority": "owner",
            "title": "Proprietor",
            "owner_rep": "Arjun",
            "source": "field_visit",
            "founded": 2015,
            "tech": ["Zoho Books", "WhatsApp Business"],
            "signals": ["Solar inverter distribution tie-up"],
            "description": "Switchgear, solar inverter, and industrial cable distributor for MEP contractors.",
        },
        {
            "id": 20,
            "name": "Prashant Hegde",
            "company": "Netravati Agro Foods",
            "domain": "netravatifoods.in",
            "email": "prashant@netravatifoods.in",
            "phone": "+91-98455-12087",
            "city": "Bengaluru",
            "industry": "food_processing",
            "employees": 52,
            "revenue_inr": 84000000,
            "seniority": "vp",
            "title": "VP Distribution",
            "owner_rep": "Priya",
            "source": "referral",
            "founded": 2016,
            "tech": ["Tally Prime", "Google Sheets"],
            "signals": ["Hiring modern-trade merchandisers"],
            "description": "Cashew, filter coffee, and dry-fruit B2B processor supplying supermarkets and hotels.",
        },
        {
            "id": 21,
            "name": "Nitin Gadkari-Desai",
            "company": "Vidarbha Cotton & Yarn",
            "domain": "vidarbhayarn.in",
            "email": "nitin@vidarbhayarn.in",
            "phone": "+91-98222-90411",
            "city": "Nagpur",
            "industry": "trading",
            "employees": 15,
            "revenue_inr": 59000000,
            "seniority": "owner",
            "title": "Partner",
            "owner_rep": "Arjun",
            "source": "field_visit",
            "founded": 2014,
            "tech": ["Vyapar", "WhatsApp Business"],
            "signals": ["Direct mill agency expansion"],
            "description": "B2B yarn and grey cloth trading house connecting spinning mills with powerloom hubs.",
        },
        {
            "id": 22,
            "name": "Shruti Mehta",
            "company": "Baroda ChemLab Supplies",
            "domain": "barodachemlab.in",
            "email": "shruti@barodachemlab.in",
            "phone": "+91-98240-55820",
            "city": "Vadodara",
            "industry": "healthcare",
            "employees": 31,
            "revenue_inr": 52000000,
            "seniority": "owner",
            "title": "Managing Partner",
            "owner_rep": "Priya",
            "source": "inbound",
            "founded": 2017,
            "tech": ["Zoho Books", "IndiaMART"],
            "signals": ["Won QC lab annual rate contract"],
            "description": "Laboratory glassware, reagents, and analytical instruments supplier for pharma QC labs.",
        },
        {
            "id": 23,
            "name": "Karan Oberoi",
            "company": "Noida FleetTech Solutions",
            "domain": "noidafleettech.com",
            "email": "karan@noidafleettech.com",
            "phone": "+91-98118-30942",
            "city": "Noida",
            "industry": "it_services",
            "employees": 44,
            "revenue_inr": 71000000,
            "seniority": "director",
            "title": "Co-Founder & Sales Head",
            "owner_rep": "Arjun",
            "source": "referral",
            "founded": 2021,
            "tech": ["HubSpot", "Slack", "AWS"],
            "signals": ["10 field installation engineers added"],
            "description": "IoT fuel-sensor and dashcam telematics vendor selling to commercial transport fleets.",
        },
        {
            "id": 24,
            "name": "Rajeshwari Pillai",
            "company": "Travancore Wellness Retail",
            "domain": "travancorewellness.in",
            "email": "rajeshwari@travancorewellness.in",
            "phone": "+91-98471-88310",
            "city": "Kochi",
            "industry": "retail",
            "employees": 64,
            "revenue_inr": 95000000,
            "seniority": "director",
            "title": "Director - Franchise Sales",
            "owner_rep": "Priya",
            "source": "whatsapp",
            "founded": 2015,
            "tech": ["Shopify", "Zoho Inventory"],
            "signals": ["Franchise expansion to 20 clinics"],
            "description": "Ayurvedic pharmacy and wellness retail chain expanding via B2B franchise outlets.",
        },
        {
            "id": 25,
            "name": "Abhishek Saxena",
            "company": "Yamuna Industrial Safety",
            "domain": "yamunasafety.in",
            "email": "abhishek@yamunasafety.in",
            "phone": "+91-98105-67219",
            "city": "Delhi",
            "industry": "trading",
            "employees": 21,
            "revenue_inr": 37000000,
            "seniority": "owner",
            "title": "Proprietor",
            "owner_rep": "Priya",
            "source": "field_visit",
            "founded": 2018,
            "tech": ["Tally Prime", "IndiaMART"],
            "signals": ["Bidding on metro contractor PPE supply"],
            "description": "PPE, fire-safety gear, and industrial footwear supplier for construction sites.",
        },
        {
            "id": 26,
            "name": "Bhavesh Shah",
            "company": "Zaveri Diamond Tools",
            "domain": "zaveritools.in",
            "email": "bhavesh@zaveritools.in",
            "phone": "+91-98252-41907",
            "city": "Surat",
            "industry": "manufacturing",
            "employees": 46,
            "revenue_inr": 83000000,
            "seniority": "owner",
            "title": "Managing Partner",
            "owner_rep": "Arjun",
            "source": "trade_show",
            "founded": 2012,
            "tech": ["Tally Prime", "WhatsApp Business"],
            "signals": ["Exporting stone-cutting blades to UAE"],
            "description": "Manufacturer of industrial diamond cutting blades and polishing consumables.",
        },
    ]

    customers: list[dict[str, Any]] = []
    for item in raw_customers:
        c = dict(item)
        if c["id"] == 14:
            c["company"] = "Coromandel Equipments"
        if c["id"] == 9:
            c["name"] = "Deepak Agarwal"
        c["profile"] = {
            "industry": c["industry"],
            "employees": c["employees"],
            "revenue_inr": c["revenue_inr"],
            "city": c["city"],
            "founded": c.pop("founded"),
            "tech": c.pop("tech"),
            "contact_title": c["title"],
            "seniority": c["seniority"],
            "signals": c.pop("signals"),
            "description": c.pop("description"),
        }
        customers.append(c)
    return customers


def _sigmoid(x: float) -> float:
    return 1.0 / (1.0 + math.exp(-x))


def _generate_history_deals(rng: random.Random, n_rows: int = 300) -> list[dict[str, Any]]:
    stages = ["new", "contacted", "qualified", "proposal", "negotiation"]
    stage_weights = [0.16, 0.22, 0.26, 0.22, 0.14]
    stage_effect = {
        "new": -1.35,
        "contacted": -0.80,
        "qualified": 0.05,
        "proposal": 0.85,
        "negotiation": 1.35,
    }

    rows: list[dict[str, Any]] = []
    for _ in range(n_rows):
        # Mixture of small, mid, and larger Indian B2B firms
        bucket = rng.random()
        if bucket < 0.50:
            employees = rng.randint(6, 48)
        elif bucket < 0.82:
            employees = rng.randint(49, 140)
        else:
            employees = rng.randint(141, 380)

        industry_code = rng.randint(0, 7)
        seniority_code = rng.choices([0, 1, 2, 3, 4], weights=[0.12, 0.22, 0.22, 0.16, 0.28])[0]

        if employees <= 45:
            amount = rng.choice([12000, 15000, 18000, 22000, 25000, 30000, 36000, 45000])
        elif employees <= 140:
            amount = rng.choice([25000, 35000, 48000, 60000, 75000, 90000])
        else:
            amount = rng.choice([65000, 85000, 110000, 145000, 180000, 220000])

        stage_at_capture = rng.choices(stages, weights=stage_weights)[0]
        competitor = 1 if rng.random() < 0.38 else 0
        touches = rng.choices([1, 2, 3, 4, 5, 6, 7, 8], weights=[0.16, 0.24, 0.22, 0.14, 0.10, 0.06, 0.05, 0.03])[0]

        if seniority_code >= 3:
            decision_maker = 1 if rng.random() < 0.85 else 0
        elif seniority_code == 2:
            decision_maker = 1 if rng.random() < 0.55 else 0
        else:
            decision_maker = 1 if rng.random() < 0.18 else 0

        if decision_maker == 1 and touches <= 3:
            reply_latency_hours = round(rng.uniform(1.5, 18.0), 1)
        else:
            reply_latency_hours = round(rng.uniform(6.0, 60.0), 1)

        source_code = rng.choices([0, 1, 2, 3, 4], weights=[0.30, 0.24, 0.20, 0.16, 0.10])[0]

        # Learnable ground-truth logit (~30% overall win rate)
        logit = -2.15
        logit += 0.95 if employees <= 50 else (-0.85 if employees > 150 else 0.05)
        logit += 0.70 if seniority_code >= 3 else (-0.45 if seniority_code <= 1 else 0.05)
        logit += 0.95 if decision_maker == 1 else -0.65
        logit += 0.80 if reply_latency_hours <= 10.0 else (-0.85 if reply_latency_hours > 28.0 else -0.05)
        logit += 0.60 if touches <= 3 else (-0.70 if touches >= 6 else -0.10)
        logit += -0.75 if competitor == 1 else 0.45
        logit += stage_effect[stage_at_capture]
        logit += 0.30 if amount <= 45000 else (-0.40 if amount >= 120000 else 0.0)
        logit += 0.35 if source_code in (0, 1) else 0.0
        logit += rng.gauss(0.0, 0.75)

        won = 1 if rng.random() < _sigmoid(logit) else 0
        rows.append(
            {
                "employees": employees,
                "industry_code": industry_code,
                "seniority_code": seniority_code,
                "amount": amount,
                "stage_at_capture": stage_at_capture,
                "competitor": competitor,
                "touches": touches,
                "reply_latency_hours": reply_latency_hours,
                "decision_maker": decision_maker,
                "source_code": source_code,
                "won": won,
            }
        )
    return rows


def generate_all(
    customers_path: Path | None = None,
    deals_csv_path: Path | None = None,
) -> tuple[Path, Path]:
    rng = random.Random(7)
    c_path = customers_path or get_seed_customers_path()
    d_path = deals_csv_path or get_history_deals_path()
    c_path.parent.mkdir(parents=True, exist_ok=True)
    d_path.parent.mkdir(parents=True, exist_ok=True)

    customers = _build_customers()
    c_path.write_text(json.dumps(customers, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    deals = _generate_history_deals(rng, n_rows=300)
    fieldnames = [
        "employees",
        "industry_code",
        "seniority_code",
        "amount",
        "stage_at_capture",
        "competitor",
        "touches",
        "reply_latency_hours",
        "decision_maker",
        "source_code",
        "won",
    ]
    with d_path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(deals)

    return c_path, d_path


if __name__ == "__main__":
    c_file, d_file = generate_all()
    with d_file.open("r", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    win_rate = sum(int(r["won"]) for r in rows) / len(rows)
    print(f"Generated {c_file} and {d_file} ({len(rows)} deals, win_rate={win_rate:.2%})")
