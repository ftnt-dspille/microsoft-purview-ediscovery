from connectors.core.connector import Connector, get_logger

from .operations import _check_health, operations

logger = get_logger('microsoft-purview-ediscovery-v2')


class MicrosoftPurviewEdiscovery(Connector):
    def execute(self, config, operation, params, **kwargs):
        action = operations.get(operation)
        if action is None:
            raise ValueError('Unknown operation: {0}'.format(operation))
        logger.info('Executing action {0}'.format(operation))
        # the platform passes connector_info through kwargs; operations that
        # persist the token cache need it
        return action(config, params or {}, **kwargs)

    def check_health(self, config, **kwargs):
        return _check_health(config, **kwargs)
