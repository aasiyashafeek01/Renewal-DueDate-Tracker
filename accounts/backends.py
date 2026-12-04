
import logging

from django.contrib.auth import get_user_model
from django.contrib.auth.backends import ModelBackend
from django.db.models import Q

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

        try:
            user = User.objects.get(
                Q(username__iexact=identifier)
                | Q(email__iexact=identifier)
                | Q(user_id__iexact=identifier)
                | Q(mobile_number=identifier)
            )
        except User.DoesNotExist:
            return None
        except User.MultipleObjectsReturned:
            logger.warning(
                'Multiple users matched login identifier "%s"; rejecting ambiguous login.',
                identifier,
            )
            return None

        if user.check_password(password) and self.user_can_authenticate(user):
            return user

        return None
