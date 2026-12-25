"""Fiyat okuyucuları. Her servis için bir modül; burada servis slug'ına göre kayıtlıdır."""

from app.fetchers.adguard import AdGuardFetcher
from app.fetchers.adobe_cc import AdobeCCFetcher
from app.fetchers.amazon_prime import AmazonPrimeFetcher
from app.fetchers.apple_arcade import AppleArcadeFetcher
from app.fetchers.apple_music import AppleMusicFetcher
from app.fetchers.babbel import BabbelFetcher
from app.fetchers.beautyplus import BeautyPlusFetcher
from app.fetchers.bein_connect import BeinConnectFetcher
from app.fetchers.bitdefender import BitdefenderFetcher
from app.fetchers.canva import CanvaFetcher
from app.fetchers.capcut import CapCutFetcher
from app.fetchers.character_ai import CharacterAIFetcher
from app.fetchers.chatgpt import ChatGPTFetcher
from app.fetchers.claude import ClaudeFetcher
from app.fetchers.coursera_plus import CourseraPlusFetcher
from app.fetchers.crunchyroll import CrunchyrollFetcher
from app.fetchers.deezer import DeezerFetcher
from app.fetchers.disney_plus import DisneyPlusFetcher
from app.fetchers.diyetkolik import DiyetkolikFetcher
from app.fetchers.dropbox import DropboxFetcher
from app.fetchers.dsmart_go import DSmartGoFetcher
from app.fetchers.duolingo import DuolingoFetcher
from app.fetchers.ea_play import EAPlayFetcher
from app.fetchers.elevenlabs import ElevenLabsFetcher
from app.fetchers.exxen import ExxenFetcher, ExxenSporFetcher
from app.fetchers.fizy import FizyFetcher
from app.fetchers.gain import GainFetcher
from app.fetchers.gameplus import GeForceNowFetcher, UbisoftPlusFetcher
from app.fetchers.getcontact import GetcontactFetcher
from app.fetchers.github_copilot import GitHubCopilotFetcher
from app.fetchers.goodnotes import GoodnotesFetcher
from app.fetchers.google_one import GoogleAIFetcher, GoogleOneFetcher
from app.fetchers.grammarly import GrammarlyFetcher
from app.fetchers.grok import GrokFetcher
from app.fetchers.hbomax import HBOMaxFetcher
from app.fetchers.hepsiburada_premium import HepsiburadaPremiumFetcher
from app.fetchers.hevy import HevyFetcher
from app.fetchers.icloud import ICloudFetcher
from app.fetchers.inshot import InShotFetcher
from app.fetchers.lifebox import LifeboxFetcher
from app.fetchers.linkedin_premium import LinkedInPremiumFetcher
from app.fetchers.meditopia import MeditopiaFetcher
from app.fetchers.meta_verified import MetaVerifiedFetcher
from app.fetchers.microsoft365 import Microsoft365Fetcher
from app.fetchers.midjourney import MidjourneyFetcher
from app.fetchers.mubi import MubiFetcher
from app.fetchers.muud import MuudFetcher
from app.fetchers.myfitnesspal import MyFitnessPalFetcher
from app.fetchers.nba_league_pass import NBALeaguePassFetcher
from app.fetchers.netflix import NetflixFetcher
from app.fetchers.notion import NotionFetcher
from app.fetchers.onepassword import OnePasswordFetcher
from app.fetchers.perplexity import PerplexityFetcher
from app.fetchers.picsart import PicsartFetcher
from app.fetchers.poe import PoeFetcher
from app.fetchers.ps_plus import PSPlusFetcher
from app.fetchers.runway import RunwayFetcher
from app.fetchers.snapchat_plus import SnapchatPlusFetcher
from app.fetchers.spotify import SpotifyFetcher
from app.fetchers.ssport_plus import SSportPlusFetcher
from app.fetchers.storytel import StorytelFetcher
from app.fetchers.strava import StravaFetcher
from app.fetchers.suno import SunoFetcher
from app.fetchers.tabii import TabiiFetcher
from app.fetchers.telegram_premium import TelegramPremiumFetcher
from app.fetchers.tivibu import TivibuFetcher
from app.fetchers.tod import TodFetcher
from app.fetchers.todoist import TodoistFetcher
from app.fetchers.trendyol_plus import TrendyolPlusFetcher
from app.fetchers.tv_plus import TVPlusFetcher
from app.fetchers.uber_one import UberOneFetcher
from app.fetchers.vn import VnFetcher
from app.fetchers.vsco import VscoFetcher
from app.fetchers.x_premium import XPremiumFetcher
from app.fetchers.xbox_game_pass import XboxGamePassFetcher
from app.fetchers.youtube_premium import YouTubePremiumFetcher
from app.fetchers.zoom import ZoomFetcher
from app.fetchers.base import Fetcher

FETCHERS: dict[str, type[Fetcher]] = {
    cls.service_slug: cls for cls in (
        Microsoft365Fetcher, ICloudFetcher, SpotifyFetcher, NetflixFetcher, HBOMaxFetcher, MubiFetcher,
        AppleMusicFetcher, DeezerFetcher, AppleArcadeFetcher, GoogleOneFetcher, SSportPlusFetcher,
        GoogleAIFetcher, ClaudeFetcher, MidjourneyFetcher, AmazonPrimeFetcher, StorytelFetcher, XPremiumFetcher,
        SnapchatPlusFetcher, TelegramPremiumFetcher,
        ChatGPTFetcher, PerplexityFetcher, DisneyPlusFetcher, GainFetcher, NotionFetcher, DropboxFetcher,
        CanvaFetcher, BabbelFetcher, TodFetcher, TVPlusFetcher, FizyFetcher,
        YouTubePremiumFetcher, PSPlusFetcher, TivibuFetcher,
        XboxGamePassFetcher, EAPlayFetcher, TabiiFetcher, GitHubCopilotFetcher, AdobeCCFetcher,
        ExxenFetcher, ExxenSporFetcher, BeinConnectFetcher, LinkedInPremiumFetcher, DuolingoFetcher,
        TrendyolPlusFetcher, SunoFetcher, CharacterAIFetcher, PoeFetcher, RunwayFetcher,
        ElevenLabsFetcher,
        CapCutFetcher, CourseraPlusFetcher, CrunchyrollFetcher, DSmartGoFetcher, GeForceNowFetcher, UbisoftPlusFetcher,
        GoodnotesFetcher, GrammarlyFetcher, LifeboxFetcher, MetaVerifiedFetcher, MuudFetcher,
        NBALeaguePassFetcher, StravaFetcher, TodoistFetcher, UberOneFetcher, ZoomFetcher,
        AdGuardFetcher, BeautyPlusFetcher, BitdefenderFetcher, DiyetkolikFetcher, GetcontactFetcher, HevyFetcher,
        HepsiburadaPremiumFetcher, GrokFetcher,
        InShotFetcher, MeditopiaFetcher, MyFitnessPalFetcher, OnePasswordFetcher, PicsartFetcher, VnFetcher, VscoFetcher,
    )
}


def get_fetcher(service_slug: str) -> Fetcher | None:
    cls = FETCHERS.get(service_slug)
    return cls() if cls else None
