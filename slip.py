import logging
import os

from dotenv import load_dotenv
from thunder_slip import Client, SDKError
from thunder_slip.errors import InputError, InvalidImageError, SlipNotFoundError
from thunder_slip.models import MatchedAccount, VerifyOptions

logger = logging.getLogger(__name__)


def verify_slips(image_data, order_total, max_valid_slips):
    load_dotenv()
    api_key = os.getenv("THUNDER_KEY")
    if not api_key:
        raise RuntimeError("THUNDER_KEY is not set")

    results = []
    valid_count = 0
    with Client(api_key=api_key) as client:
        for image in image_data:
            try:
                result = client.verify.bank_by_image(
                    image,
                    VerifyOptions(
                        match_account=True,
                        match_amount=order_total,
                        check_duplicate=True,
                    ),
                )
            except (InputError, InvalidImageError, SlipNotFoundError):
                results.append(False)
                continue
            except SDKError:
                logger.exception("Thunder failed while verifying a payment slip")
                results.append(None)
                break

            is_valid = (
                result.is_duplicate is False
                and result.is_amount_matched is True
                and isinstance(result.matched_account, MatchedAccount)
            )
            results.append(is_valid)
            if is_valid:
                valid_count += 1
                if valid_count >= max_valid_slips:
                    break

    return results