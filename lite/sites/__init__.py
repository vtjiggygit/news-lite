"""The outlets, in the order the landing page lists them (grouped by their `group`, in order of first appearance).

The outlets in MORE (added 2026-11-19) are behind the "More outlets" switch: listed only on devices that turn it
on (or everywhere once core.MORE_OUTLETS_DEFAULT is True). Each joins the end of its group.

Not listed: Phys.org (its reader is in more_tech.py; on 2026-11-20, after a day of testing, it started answering
with 429 Too Many Requests and 403s, so Popular Science took its place), Thrifty Traveler (since 2026-10-12 it answers automated requests with a bot challenge and has
switched off its API and feed; its reader stays in wp_sites.py) and AP News (bot challenge throughout).
"""

from lite.sites.aljazeera import AlJazeera
from lite.sites.ars import ArsTechnica
from lite.sites.bbc import Bbc
from lite.sites.bollywood import BOLLYWOOD
from lite.sites.cnbc import Cnbc
from lite.sites.cnet import Cnet
from lite.sites.engadget import Engadget
from lite.sites.espn import Espn
from lite.sites.future import Kiplinger, LiveScience, SpaceCom
from lite.sites.guardian import Guardian
from lite.sites.gsmarena import GsmArena
from lite.sites.gulf import GulfTimes, KhaleejTimes
from lite.sites.finance import MotleyFool, Stocktwits, Trefis, YahooFinance
from lite.sites.hackernews import HackerNews
from lite.sites.loyaltylobby import Axios, LoyaltyLobby, TheStreet
from lite.sites.ndtv import Ndtv
from lite.sites.newsrooms import CbsNews, NbcNews, Npr, TheRegister
from lite.sites.omat import Omat
from lite.sites.pcmag import PcMag
from lite.sites.seattle import Fox13, Kiro7, Komo
from lite.sites.seattletimes import SeattleTimes
from lite.sites.slashdot import Slashdot
from lite.sites.tomshardware import TomsHardware
from lite.sites.toi import TimesOfIndia
from lite.sites.tpg import PointsGuy
from lite.sites.verge import FieldGulls, Verge
from lite.sites.web import Web
from lite.sites.wsj import Wsj
from lite.sites.valnet import AndroidPolice, HowToGeek, SimpleFlying, Xda
from lite.sites.wp_sites import (BoardingArea, DoctorOfCredit, Electrek, FrequentMiler, GeekWire, MyNorthwest,
                                 NineToFiveGoogle, NineToFiveMac, PcWorld, Quanta, TechCrunch, TheHill,
                                 ViewFromTheWing, WallSt247)

from lite.sites.more_blogs import (AwardWallet, CapitolHillSeattle, HeadForPoints, KirklandReporter, LiveAndLetsFly,
                                   Nasa, PopularScience, PrinceOfTravel, ProPublica, PubliCola, Pyok, ScienceAlert,
                                   TheStranger, UpgradedPoints, WestSeattleBlog, WolfStreet, ZdNet)
from lite.sites.more_news import (AbcAustralia, AbcNews, BusinessStandard, Cbc, CbsSports, Conversation, FoxBusiness,
                                  FoxNews, France24, GulfNews, HindustanTimes, Independent, IndianExpress, Livemint,
                                  LookoutLanding, Scroll, Semafor, SportingNews, TheNational, YahooSports)
from lite.sites.more_tech import (AndroidAuthority, AndroidCentral, AppleInsider, BleepingComputer, Gizmodo, Mashable,
                                  MacRumors, NewAtlas, ScienceDaily, Smithsonian, TechRadar, WindowsCentral, Wired)

BASE = [
    # News
    TimesOfIndia, Guardian, Bbc, Npr, CbsNews, NbcNews, Ndtv, AlJazeera, KhaleejTimes, GulfTimes, Axios, TheHill, Wsj,
    # Tech
    Cnet, Xda, AndroidPolice, NineToFiveGoogle, NineToFiveMac, ArsTechnica, Verge, Engadget, TechCrunch,
    HackerNews, Slashdot, TheRegister, HowToGeek, Electrek, GsmArena, TomsHardware, PcMag, PcWorld,
    # Science
    SpaceCom, LiveScience, Quanta,
    # Points & travel
    PointsGuy, Omat, FrequentMiler, ViewFromTheWing, DoctorOfCredit, SimpleFlying, LoyaltyLobby, BoardingArea,
    # Seattle
    SeattleTimes, Komo, Kiro7, Fox13, GeekWire, MyNorthwest,
    # Sports
    Espn, FieldGulls,
    # Bollywood (2026-12-03)
    *BOLLYWOOD,
    # Finance
    Cnbc, YahooFinance, Stocktwits, MotleyFool, TheStreet, Kiplinger, Trefis, WallSt247,
]

MORE = [
    # News
    AbcNews, Cbc, Independent, France24, AbcAustralia, Conversation, ProPublica, Semafor, FoxNews, IndianExpress,
    HindustanTimes, Scroll, GulfNews, TheNational,
    # Tech
    Wired, Mashable, ZdNet, Gizmodo, AndroidAuthority, AndroidCentral, MacRumors, AppleInsider, WindowsCentral,
    BleepingComputer, TechRadar,
    # Science
    ScienceDaily, PopularScience, ScienceAlert, Nasa, Smithsonian, NewAtlas,
    # Points & travel
    UpgradedPoints, LiveAndLetsFly, HeadForPoints, Pyok, PrinceOfTravel, AwardWallet,
    # Seattle
    TheStranger, PubliCola, WestSeattleBlog, KirklandReporter, CapitolHillSeattle,
    # Sports
    CbsSports, YahooSports, SportingNews, LookoutLanding,
    # Finance
    FoxBusiness, Livemint, BusinessStandard, WolfStreet,
]

# Each group's outlets together (the feed draws a heading wherever the group changes), the original ones first.
GROUPS = list(dict.fromkeys(site.group for site in BASE))
SITES = sorted(BASE + MORE, key=lambda site: GROUPS.index(site.group)) + [
    Web,  # the general reader for /go/ links to sites without an outlet (not listed)
]
