from os import path as _path
from re import search as _re_search, MULTILINE as _RE_MULTILINE

from httpx import AsyncClient, AsyncHTTPTransport, Timeout
from urllib3 import disable_warnings
from urllib3.exceptions import InsecureRequestWarning

from .job_functions import JobFunctions
from .exception import APIConnectionError


class SabnzbdClient(JobFunctions):

    LOGGED_IN = False

    def __init__(
        self,
        host: str,
        api_key: str,
        port: str = "8070",
        VERIFY_CERTIFICATE: bool = False,
        RETRIES: int = 10,
        HTTPX_REQUETS_ARGS: dict = None,
        api_key_file: str = "sabnzbd/SABnzbd.ini",
    ):
        if HTTPX_REQUETS_ARGS is None:
            HTTPX_REQUETS_ARGS = {}
        self._base_url = f"{host.rstrip('/')}:{port}"
        self._default_params = {"apikey": api_key, "output": "json"}
        self._configured_api_key = api_key
        self._api_key_file = api_key_file
        self._api_key_cache = (None, None)
        self._api_url = None
        self._VERIFY_CERTIFICATE = VERIFY_CERTIFICATE
        self._RETRIES = RETRIES
        self._HTTPX_REQUETS_ARGS = HTTPX_REQUETS_ARGS
        self._http_session = None
        if not self._VERIFY_CERTIFICATE:
            disable_warnings(InsecureRequestWarning)
        super().__init__()

    def _session(self):
        if self._http_session is not None:
            return self._http_session

        transport = AsyncHTTPTransport(
            retries=self._RETRIES, verify=self._VERIFY_CERTIFICATE
        )

        self._http_session = AsyncClient(
            base_url=self._base_url,
            transport=transport,
            timeout=Timeout(connect=60, read=60, write=60, pool=None),
            follow_redirects=True,
            verify=self._VERIFY_CERTIFICATE,
            **self._HTTPX_REQUETS_ARGS,
        )

        return self._http_session

    def _resolve_api_key(self):
        # SABnzbd generates a random api_key when SABnzbd.ini is first
        # created (e.g. when the ini shipped with the bot is missing),
        # which will not match the statically configured key. Prefer the
        # key actually present in the ini; fall back to the configured
        # one when the file/key is absent. Cached by file mtime.
        try:
            mtime = _path.getmtime(self._api_key_file)
        except OSError:
            return self._configured_api_key
        cached_mtime, cached_key = self._api_key_cache
        if cached_key is not None and mtime == cached_mtime:
            return cached_key
        try:
            with open(self._api_key_file, encoding="utf-8", errors="ignore") as f:
                content = f.read()
        except OSError:
            return self._configured_api_key
        match = _re_search(r"^\s*api_key\s*=\s*(\S+)", content, _RE_MULTILINE)
        key = match.group(1) if match else self._configured_api_key
        self._api_key_cache = (mtime, key)
        return key

    async def call(
        self,
        params: dict = None,
        requests_args: dict = None,
        **kwargs,
    ):
        if requests_args is None:
            requests_args = {}
        session = self._session()
        params |= kwargs
        api_params = {"apikey": self._resolve_api_key(), "output": "json"}
        api_params.update(params)
        if self._api_url is None:
            # SABnzbd >= 5 serves the API at /api only; older versions
            # used /sabnzbd/api. Probe /api first, fall back on 404,
            # and remember whichever works.
            res = await session.get(url="/api", params=api_params, **requests_args)
            if res.status_code == 404:
                self._api_url = "/sabnzbd/api"
                res = await session.get(
                    url=self._api_url, params=api_params, **requests_args
                )
            else:
                self._api_url = "/api"
        else:
            res = await session.get(
                url=self._api_url, params=api_params, **requests_args
            )
        try:
            response = res.json()
        except Exception:
            raise APIConnectionError(
                f"Failed to connect to API! Status: {res.status_code}, url: {self._api_url}"
            )
        if response is None:
            raise APIConnectionError("Failed to connect to API!")
        return response

    async def close(self):
        if self._http_session is not None:
            await self._http_session.aclose()
            self._http_session = None
