"""The readers, in port order: news (CNET), omat, tpg, guardian."""

from lite.sites.cnet import Cnet
from lite.sites.guardian import Guardian
from lite.sites.omat import Omat
from lite.sites.tpg import PointsGuy

SITES = [Cnet, Omat, PointsGuy, Guardian]
