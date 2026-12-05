
import logging

from django.contrib.auth import get_user_model
from django.contrib.auth.backends import ModelBackend
from django.db.models import Q

from .phone_utils import normalize_mobile_number

logger = logging.getLogger(__name__)


class IdentifierBackend(ModelBackend):

    def authenticate(self, request, username=None, password=None, **kwargs):
        raw_identifier = username or kwargs.get('identifier')

        if not raw_identifier or not password:
            return None

        identifier = raw_identifier.strip()

        if not identifier:
            return None

        User = get_user_model()

        # Match email, username and user ID case-insensitively.
        identifier_query = (
            Q(username__iexact=identifier)
            | Q(email__iexact=identifier)
            | Q(user_id__iexact=identifier)
        )

        # If the identifier looks like an international phone number,
        # normalize it before comparing it with the stored number.
        if identifier.startswith('+'):
            try:
                normalized_mobile = normalize_mobile_number(identifier)
                identifier_query |= Q(mobile_number=normalized_mobile)
            except Exception:
                # An invalid phone number should not prevent an
                # email, username or user ID from being checked.
                pass

        try:
            user = User.objects.get(identifier_query)

        except User.DoesNotExist:
            return None

        except User.MultipleObjectsReturned:
            logger.warning(
                'Multiple users matched login identifier; rejecting ambiguous login.'
            )
            return None

        if user.check_password(password) and self.user_can_authenticate(user):
            return user

        return None
