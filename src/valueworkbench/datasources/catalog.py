"""Popular series for sources that have no search API (BLS, EIA) or a thin one (Census).

(id, title, units, frequency, extra search words). Search matches every word of the query against the
title, the ID and the extra words; an empty query lists them all. Any other series can be typed in by ID.
"""
from __future__ import annotations

from .base import Hit, matches

BLS = [
    ("CUUR0000SA0", "CPI-U: All items, U.S. city average (NSA)", "Index 1982-84=100", "Monthly", "inflation consumer prices"),
    ("CUSR0000SA0", "CPI-U: All items, U.S. city average (SA)", "Index 1982-84=100", "Monthly", "inflation consumer prices"),
    ("CUSR0000SA0L1E", "CPI-U: All items less food and energy (core, SA)", "Index 1982-84=100", "Monthly", "inflation core"),
    ("CUUR0000SAS", "CPI-U: Services (NSA)", "Index 1982-84=100", "Monthly", "inflation"),
    ("CUUR0000SEHA", "CPI-U: Rent of primary residence (NSA)", "Index 1982-84=100", "Monthly", "housing shelter"),
    ("CUUR0000SAF11", "CPI-U: Food at home (NSA)", "Index 1982-84=100", "Monthly", "grocery"),
    ("CUUR0000SEFV", "CPI-U: Food away from home (NSA)", "Index 1982-84=100", "Monthly", "restaurants menu prices"),
    ("CUUR0000SETB01", "CPI-U: Gasoline, all types (NSA)", "Index 1982-84=100", "Monthly", "fuel energy"),
    ("WPUFD4", "PPI: Final demand (SA)", "Index Nov 2009=100", "Monthly", "producer prices inflation"),
    ("WPU03THRU15", "PPI: Industrial commodities (NSA)", "Index 1982=100", "Monthly", "producer prices"),
    ("CES0000000001", "All employees, total nonfarm (SA)", "Thousands of persons", "Monthly", "payrolls jobs employment"),
    ("LNS14000000", "Unemployment rate (SA)", "Percent", "Monthly", "jobs labor"),
    ("LNS11300000", "Labor force participation rate (SA)", "Percent", "Monthly", "jobs labor"),
    ("CES0500000003", "Average hourly earnings, total private (SA)", "Dollars per hour", "Monthly", "wages pay labor cost"),
    ("CES0500000002", "Average weekly hours, total private (SA)", "Hours", "Monthly", "hours labor"),
    ("CES2000000001", "All employees, construction (SA)", "Thousands of persons", "Monthly", "jobs builders housing"),
    ("CES3000000001", "All employees, manufacturing (SA)", "Thousands of persons", "Monthly", "jobs factory industrial"),
    ("CES4200000001", "All employees, retail trade (SA)", "Thousands of persons", "Monthly", "jobs stores"),
    ("CES6056170001", "All employees, services to buildings and dwellings (SA)", "Thousands of persons", "Monthly",
     "jobs pest control janitorial landscaping"),
    ("CES7072200001", "All employees, food services and drinking places (SA)", "Thousands of persons", "Monthly",
     "jobs restaurants"),
    ("JTS000000000000000JOL", "JOLTS: Job openings, total nonfarm (SA)", "Thousands", "Monthly", "jobs vacancies"),
    ("JTS000000000000000QUR", "JOLTS: Quits rate, total nonfarm (SA)", "Percent", "Monthly", "jobs turnover"),
    ("PRS85006092", "Nonfarm business labor productivity, % change (SA annual rate)", "Percent", "Quarterly",
     "output per hour"),
    ("PRS85006112", "Nonfarm business unit labor costs, % change (SA annual rate)", "Percent", "Quarterly", "wages"),
    ("CIU1010000000000I", "Employment Cost Index: total compensation, civilian (NSA)", "Index Dec 2005=100",
     "Quarterly", "wages benefits labor cost eci"),
]

# Census EITS: "program:category_code:data_type_code:SA|NSA". Values are $ millions unless noted.
CENSUS = [
    ("marts:44X72:SM:SA", "Advance retail sales: retail trade and food services, total", "Millions of dollars",
     "Monthly", "consumer spending"),
    ("marts:44Y72:SM:SA", "Advance retail sales: retail and food services excl. motor vehicles", "Millions of dollars",
     "Monthly", "consumer spending ex autos"),
    ("marts:44000:SM:SA", "Advance retail sales: retail trade, total", "Millions of dollars", "Monthly", "consumer"),
    ("marts:722:SM:SA", "Advance retail sales: food services and drinking places", "Millions of dollars", "Monthly",
     "restaurants"),
    ("marts:454:SM:SA", "Advance retail sales: nonstore retailers", "Millions of dollars", "Monthly", "ecommerce online"),
    ("marts:445:SM:SA", "Advance retail sales: food and beverage stores", "Millions of dollars", "Monthly", "grocery"),
    ("marts:441:SM:SA", "Advance retail sales: motor vehicle and parts dealers", "Millions of dollars", "Monthly", "autos"),
    ("marts:444:SM:SA", "Advance retail sales: building materials and garden", "Millions of dollars", "Monthly",
     "home improvement"),
    ("m3:MTM:VS:SA", "Manufacturers' shipments: total manufacturing", "Millions of dollars", "Monthly", "factory orders m3"),
    ("m3:MTM:NO:SA", "Manufacturers' new orders: total manufacturing", "Millions of dollars", "Monthly", "factory orders m3"),
    ("m3:MDM:NO:SA", "Manufacturers' new orders: durable goods", "Millions of dollars", "Monthly", "durables m3"),
    ("m3:NXA:NO:SA", "New orders: nondefense capital goods excl. aircraft", "Millions of dollars", "Monthly",
     "core capex m3"),
    ("m3:MTM:TI:SA", "Manufacturers' total inventories: total manufacturing", "Millions of dollars", "Monthly", "m3"),
    ("resconst:STARTS:TOTAL:SA", "Housing starts: total (SA annual rate)", "Thousands of units", "Monthly",
     "residential construction homes"),
    ("resconst:PERMITS:TOTAL:SA", "Building permits: total (SA annual rate)", "Thousands of units", "Monthly",
     "residential construction homes"),
]

# EIA: v1-style series IDs, read through the API v2 /seriesid/ route.
EIA = [
    ("PET.RWTC.D", "WTI crude oil spot price, Cushing OK", "Dollars per barrel", "Daily", "oil"),
    ("PET.RWTC.M", "WTI crude oil spot price, Cushing OK (monthly)", "Dollars per barrel", "Monthly", "oil"),
    ("PET.RBRTE.D", "Brent crude oil spot price", "Dollars per barrel", "Daily", "oil"),
    ("NG.RNGWHHD.D", "Henry Hub natural gas spot price", "Dollars per MMBtu", "Daily", "natural gas"),
    ("NG.RNGWHHD.M", "Henry Hub natural gas spot price (monthly)", "Dollars per MMBtu", "Monthly", "natural gas"),
    ("PET.EMM_EPMR_PTE_NUS_DPG.W", "US regular gasoline retail price", "Dollars per gallon", "Weekly", "fuel pump"),
    ("PET.EMD_EPD2D_PTE_NUS_DPG.W", "US on-highway diesel retail price", "Dollars per gallon", "Weekly",
     "fuel trucking fleet"),
    ("PET.WCRSTUS1.W", "US crude oil stocks excl. SPR", "Thousand barrels", "Weekly", "inventories oil"),
    ("PET.WCRFPUS2.W", "US field production of crude oil", "Thousand barrels per day", "Weekly", "oil output"),
    ("ELEC.PRICE.US-ALL.M", "Average retail price of electricity, all sectors", "Cents per kWh", "Monthly", "power"),
    ("ELEC.PRICE.US-RES.M", "Average retail price of electricity, residential", "Cents per kWh", "Monthly", "power"),
    ("ELEC.SALES.US-ALL.M", "Retail sales of electricity, all sectors", "Million kWh", "Monthly", "power demand"),
]


def search_catalog(rows, source: str, query: str) -> list[Hit]:
    q = query.strip()
    return [Hit(source, i, t, u, f, "Popular series (bundled list).") for i, t, u, f, extra in rows
            if not q or matches(q, i, t, extra)]
