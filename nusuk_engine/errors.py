"""أنواع الأخطاء: نفرّق بين الخطأ العابر (يستحق إعادة المحاولة) والخطأ النهائي (بيانات خاطئة)"""


class FlowError(Exception):
    """خطأ في مسار الأتمتة. retryable=True يعني أن إعادة المحاولة قد تنجح (شبكة/لاج/OTP متأخر)"""

    def __init__(self, message: str, retryable: bool = True, code: str = "flow_error"):
        super().__init__(message)
        self.retryable = retryable
        self.code = code


class DataError(FlowError):
    """بيانات المعتمر مرفوضة من نسك (جواز/تأشيرة/إيميل غير صحيح) - لا فائدة من إعادة المحاولة"""

    def __init__(self, message: str, code: str = "data_error"):
        super().__init__(message, retryable=False, code=code)


class MailAuthError(FlowError):
    def __init__(self, message: str):
        super().__init__(message, retryable=False, code="mail_auth")


class NetworkDown(FlowError):
    def __init__(self, message: str = "الإنترنت مقطوع لفترة طويلة"):
        super().__init__(message, retryable=True, code="network_down")
