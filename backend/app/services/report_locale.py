"""Report language is selected per download, independently of the scan language."""


class ReportLocale:
    def __init__(self, locale: str):
        self.lang = "en" if locale.lower().split("-")[0] == "en" else "zh-CN"

    def __call__(self, zh: str, en: str) -> str:
        return en if self.lang == "en" else zh
