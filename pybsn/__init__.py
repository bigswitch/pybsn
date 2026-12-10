import ipaddress
import json
import logging
import re
import urllib.parse
import warnings
from dataclasses import dataclass
from string import Template
from typing import Any, Dict, List, Optional, Union
from urllib.parse import urlparse

import requests
import urllib3.util
from urllib3.exceptions import InsecureRequestWarning
from urllib3.util.retry import Retry

warnings.simplefilter("ignore", InsecureRequestWarning)

logger = logging.getLogger("pybsn")

DATA_PREFIX = "/api/v1/data/"
RPC_PREFIX = "/api/v1/rpc/"
SCHEMA_PREFIX = "/api/v1/schema/"

# Type aliases
JSONPrimitive = Union[None, bool, int, float, str]
JSONValue = Union[JSONPrimitive, Dict[str, Any], List[Any]]  # Any allows nested structures
TimeoutType = Union[None, float, "_ClientTimeout", urllib3.util.Timeout]
RetriesType = Union[None, int, Retry]


class EndpointDiscoveryError(Exception):
    """No probed endpoint returned a usable BigDB response."""


class _ClientTimeout:
    pass


"""Use the timeout that has been specified by the client."""
CLIENT_TIMEOUT = _ClientTimeout()


class Node(object):
    """Higher level "Node" abstraction for PyBSN.

    In this abstraction, the BigDB tree is represented as dynamically created nodes. You can
    navigate through the tree by traversing the child nodes of the root object.

    Hyphens (-) in the REST API are converted to _ for python.

    E.g.,
      root.core.switch references the node controller/core/switch
      root.core.switch_config references the node controller/core/switch-config

    On a node, you can call HTTP methods, e.g.,

    root.core.switch_config.post(switch_data)

    would insert the switch as defined by switch_data to /controller/core/switch-config.

    You can also add predicates to the path using filter() and map():

    E.g.,
      root.core.switch.match(mac_address='14:18:77:96:8b:d6').get()
    is converted to
      GET .../controller/core/switch[mac-address="14:18:77:96:8b:d6"]
    and retrieves the core/switch subtree for the given switch.

    Nodes that cannot be represented as properties because their name is a python
    keyword (e.g., global), can be accessed by dictionary style access, e.g.

    root.os.config["global"].
    """

    def __init__(self, path: str, connection: "BigDbClient") -> None:
        self._path = path
        self._connection = connection

    def __getattr__(self, name: str) -> "Node":
        """Provides node traversal access to child nodes (root.core.switch_config).

        As hyphens cannot be used in identifiers in python, they are converted to underscores here.
        """
        return self[name.replace("_", "-")]

    def __getitem__(self, name: str) -> "Node":
        """Provides dictionary style access to child nodes, e.g., root["os"]["global"]["config"].

        Note that the parameter values are used as-is in BigDB, i.e., use hyphens not underscores here.

        E.g., root["core"]["switch-config"].

        """
        return Node(self._path + "/" + name, self._connection)

    def get(self, params: Optional[Dict[str, str]] = None, timeout: TimeoutType = CLIENT_TIMEOUT) -> Any:
        """Retrieve the data stored in BigDB at the path identified by this node.

        :params params: Optional hash of parameters that will be appended to the query
            e.g., {'state-type': 'global-config'} would restrict the state to global config.
        :param timeout: Amount of time to wait for response before timing out.
            None indicates to wait forever.
            CLIENT_TIMEOUT indicates to use the default value from BigDbClient.
            A float is the number of seconds.
            Otherwise a urllib3.util.Timeout strategy can be used.
        :return: Deserialized JSON data from BigDB. Typically a list, but may be a
            single value if params={'single': 'true'} is used.
        """
        return self._connection.get(self._path, params, timeout=timeout)

    def post(
        self, data: JSONValue, params: Optional[Dict[str, str]] = None, timeout: TimeoutType = CLIENT_TIMEOUT
    ) -> requests.Response:
        """Inserts (POST) the given data to BigDB at the path identified by this node.

        :param data: JSON-serializable data to post (dict, list, or primitive).
            Note that dict keys must use BigDB schema format (hyphens, not underscores).
        :params params: Optional hash of parameters that will be appended to the query
            e.g., {'state-type': 'global-config'} would restrict the state to global config.
        :param timeout: Amount of time to wait for response before timing out.
            None indicates to wait forever.
            CLIENT_TIMEOUT indicates to use the default value from BigDbClient.
            A float is the number of seconds.
            Otherwise a urllib3.util.Timeout strategy can be used.
        """
        return self._connection.post(self._path, data, params, timeout=timeout)

    def put(
        self, data: JSONValue, params: Optional[Dict[str, str]] = None, timeout: TimeoutType = CLIENT_TIMEOUT
    ) -> requests.Response:
        """Replaces (PUT) the given data in BigDB at the path identified by this node.

        :param data: JSON-serializable data to post (dict, list, or primitive).
            Note that dict keys must use BigDB schema format (hyphens, not underscores).
        :params params: Optional hash of parameters that will be appended to the query
            e.g., {'state-type': 'global-config'} would restrict the state to global config.
        :param timeout: Amount of time to wait for response before timing out.
            None indicates to wait forever.
            CLIENT_TIMEOUT indicates to use the default value from BigDbClient.
            A float is the number of seconds.
            Otherwise a urllib3.util.Timeout strategy can be used.
        """
        return self._connection.put(self._path, data, params, timeout=timeout)

    def patch(
        self, data: JSONValue, params: Optional[Dict[str, str]] = None, timeout: TimeoutType = CLIENT_TIMEOUT
    ) -> requests.Response:
        """Updates (PATCH) the given data in BigDB at the path identified by this node.

        :param data: JSON-serializable data to post (dict, list, or primitive).
            Note that dict keys must use BigDB schema format (hyphens, not underscores).
        :params params: Optional hash of parameters that will be appended to the query
            e.g., {'state-type': 'global-config'} would restrict the state to global config.
        :param timeout: Amount of time to wait for response before timing out.
            None indicates to wait forever.
            CLIENT_TIMEOUT indicates to use the default value from BigDbClient.
            A float is the number of seconds.
            Otherwise a urllib3.util.Timeout strategy can be used.
        """
        return self._connection.patch(self._path, data, params, timeout=timeout)

    def delete(self, params: Optional[Dict[str, str]] = None, timeout: TimeoutType = CLIENT_TIMEOUT) -> requests.Response:
        """Delete the data stored in BigDB at the path identified by this node.
        :params params: Optional hash of parameters that will be appended to the query
            e.g., {'state-type': 'global-config'} would restrict the state to global config.
        :param timeout: Amount of time to wait for response before timing out.
            None indicates to wait forever.
            CLIENT_TIMEOUT indicates to use the default value from BigDbClient.
            A float is the number of seconds.
            Otherwise a urllib3.util.Timeout strategy can be used.
        """
        return self._connection.delete(self._path, params=params, timeout=timeout)

    def schema(self, timeout: TimeoutType = CLIENT_TIMEOUT) -> Dict[str, Any]:
        """Retrieve the schema for BigDB at the path identified by this node.
        :param timeout: Amount of time to wait for response before timing out.
            None indicates to wait forever.
            CLIENT_TIMEOUT indicates to use the default value from BigDbClient.
            A float is the number of seconds.
            Otherwise a urllib3.util.Timeout strategy can be used.
        """
        return self._connection.schema(self._path, timeout=timeout)

    def rpc(
        self, data: Optional[JSONValue] = None, params: Optional[Dict[str, str]] = None, timeout: TimeoutType = CLIENT_TIMEOUT
    ) -> Any:
        """Invoke the BigDB RPC endpoint identified by this node.

                 :param data to provide as RPC input to BigDB.
                    Note that the data provided here is passed to BigDB as-is; i.e., use hyphens.
                 :params params: Optional hash of parameters that will be appended to the query
        e.g., {'initiate-async-id': '(async-id-here)'} would initiate RPC call asynchronously.
                 :return Deserialized output data returned by the RPC endpoint (typically a dict),
                    or None for 204 No Content / 202 Accepted responses.
                :param timeout: Amount of time to wait for response before timing out.
                    None indicates to wait forever.
                    CLIENT_TIMEOUT indicates to use the default value from BigDbClient.
                    A float is the number of seconds.
                    Otherwise a urllib3.util.Timeout strategy can be used.
        """
        return self._connection.rpc(self._path, data, params, timeout=timeout)

    def match(self, **kwargs: Any) -> "Node":
        """Adds exact match predicates to the path represented by the current Node. Returns
        a Node representing the new path.

        Supply the child element(s) to match on as keyword parameters:
        * The name of the parameter indicates the child element to match on
           (hyphens converted to underscores)
        * The value of the parameter indicates the desired value

        E.g.,
        node.match(mac_address="01:02:03:04:05:05:06")
        translates into the BigDB Path

        .../node[mac-address="14:18:77:96:8b:d6"]
        """
        for k, v in kwargs.items():
            self = self.filter("%s=$x" % k.replace("_", "-"), x=v)

        return self

    def filter(self, template: str, *args: Any, **kwargs: Any) -> "Node":
        """Adds a predicate to the path represented by the current Node. Returns
        a Node representing the new path.

        :param :template the predicate to add. Any template variables (e.g., $x)
               will be replaced with values retrieved from the keyword arguments

        E.g., to retrieve all BCF segments with a member ID smaller than 1000, you
        might do:
        root.applications.bcf.tenant.segment.filter("member-vlan<$max", max=1000).get()

        Here,
        segment.filter("member-vlan<$max", max=1000)
        translates into the BigDB path:
        .../segment[member-vlan<1000]
        """

        kwargs = {k: _normalize(v) for k, v in kwargs.items()}
        predicate = "[" + Template(template).substitute(**kwargs) + "]"
        return Node(self._path + predicate, self._connection)

    def __call__(self, timeout: TimeoutType = CLIENT_TIMEOUT) -> Any:
        """Execute get method.
        :param timeout: Amount of time to wait for response before timing out.
            None indicates to wait forever.
            CLIENT_TIMEOUT indicates to use the default value from BigDbClient.
            A float is the number of seconds.
            Otherwise a urllib3.util.Timeout strategy can be used.
        """
        return self.get(timeout=timeout)

    def __enter__(self) -> "Node":
        return self

    def __exit__(self, *args: Any) -> None:
        pass

    def __repr__(self) -> str:
        return "Node(%s)" % self._path


class BigDbClient(object):
    """
    Low level BigDB API client. Exposes Basic API methods to retrieve and manipulate data in the API,
    as well as to invoke RPCs.

    The higher-level Node interface to pybsn can be accessed via
    client.root
    """

    """How long to wait for a request to timeout.
        None is used to indicate to wait forever.
        A float is the number of seconds.
        Otherwise a urllib3.util.Timeout strategy can be used.
    """
    default_timeout: Optional[Union[float, urllib3.util.Timeout]] = None
    url: str
    session: requests.Session
    root: Node

    def __init__(
        self, url: str, session: requests.Session, timeout: Optional[Union[float, urllib3.util.Timeout]] = None
    ) -> None:
        """Create a new BigDBClient. Generally, you should use pybsn.connect() to get an instance.

        Parameters:
            :param url: the base URL/origin of the BigDB server. Usually, https://<ip>:8443/
            :param session: requests session to use; set by connect
        :param timeout: Amount of time to wait for response before timing out.
            None indicates to wait forever.
            A float is the number of seconds.
            Otherwise a urllib3.util.Timeout strategy can be used.

            The timeout value will be used by any following calls of
            the BigDbClient unless it is modified, or the timeout is
            overridden.
        """
        self.url = url
        self.session = session
        self.root = Node("controller", self)
        self.default_timeout = timeout

    def _effective_timeout(self, timeout: TimeoutType) -> Optional[Union[float, urllib3.util.Timeout]]:
        """Calculate the timeout value for a request.

        :param timeout: Override for this request.
            None indicates to wait forever.
            CLIENT_TIMEOUT indicates to use the default value from BigDbClient.
            A float is the number of seconds.
            Otherwise a urllib3.util.Timeout strategy can be used.

        :return: None or the value to use to limit the waiting time.
        """
        if timeout == CLIENT_TIMEOUT:
            return self.default_timeout
        # At this point, timeout is not CLIENT_TIMEOUT, so it's one of: None, float, or urllib3.util.Timeout
        return timeout  # type: ignore[return-value]

    def get(self, path: str, params: Optional[Dict[str, str]] = None, timeout: TimeoutType = CLIENT_TIMEOUT) -> Any:
        """Retrieves information from the REST API using the GET method.

        :param path: the URL path to retrieve the data from; does not include the prefix
              (/api/v1/data).
        :param params: request parameters to attach
        :param timeout: Amount of time to wait for response before timing out.
            None indicates to wait forever.
            CLIENT_TIMEOUT indicates to use the default value from BigDbClient.
            A float is the number of seconds.
            Otherwise a urllib3.util.Timeout strategy can be used.
        :return: Deserialized JSON data from BigDB. Typically a list, but may be a
            single value if params={'single': 'true'} is used.
        """
        return self._request("GET", path, params=params, timeout=timeout).json()

    def rpc(
        self,
        path: str,
        data: Optional[JSONValue],
        params: Optional[Dict[str, str]] = None,
        timeout: TimeoutType = CLIENT_TIMEOUT,
    ) -> Any:
        """Invokes an RPC endpoint on the REST API.

        :param path: the path path of the RPC to invoke. Does not include the prefix.
              (/api/v1/rpc).
        :param data: JSON serializable input data for the RPC.
        :param params: request parameters to attach
        :param timeout: Amount of time to wait for response before timing out.
            None indicates to wait forever.
            CLIENT_TIMEOUT indicates to use the default value from BigDbClient.
            A float is the number of seconds.
            Otherwise a urllib3.util.Timeout strategy can be used.
        :return: Deserialized RPC output (typically a dict), or None for 204/202 responses.
        """
        response = self._request("POST", path, data=self._dump_if_present(data), rpc=True, params=params, timeout=timeout)
        if response.status_code == requests.codes.no_content:
            return None
        elif response.status_code == requests.codes.accepted:
            try:
                return response.json()
            except (json.JSONDecodeError, ValueError):
                return None
        else:
            return response.json()

    def post(
        self, path: str, data: JSONValue, params: Optional[Dict[str, str]] = None, timeout: TimeoutType = CLIENT_TIMEOUT
    ) -> requests.Response:
        """Inserts new data to the BigDB REST API via the POST method.

        :param path: the path at which to insert data. Does not include the prefix.
              (/api/v1/data).
        :param data: JSON serializable data to insert
        :param params: request parameters to attach
        :param timeout: Amount of time to wait for response before timing out.
            None indicates to wait forever.
            CLIENT_TIMEOUT indicates to use the default value from BigDbClient.
            A float is the number of seconds.
            Otherwise a urllib3.util.Timeout strategy can be used.
        :return: Response object
        """
        return self._request("POST", path, data=self._dump_if_present(data), params=params, timeout=timeout)

    def put(
        self, path: str, data: JSONValue, params: Optional[Dict[str, str]] = None, timeout: TimeoutType = CLIENT_TIMEOUT
    ) -> requests.Response:
        """Replaces data in the BigDB REST API via the PUT method.

        :param path: the path at which to insert data. Does not include the prefix.
              (/api/v1/data).
        :param data: JSON serializable to replace.
        :param params: request parameters to attach
        :param timeout: Amount of time to wait for response before timing out.
            None indicates to wait forever.
            CLIENT_TIMEOUT indicates to use the default value from BigDbClient.
            A float is the number of seconds.
            Otherwise a urllib3.util.Timeout strategy can be used.
        :return: Response object
        """
        return self._request("PUT", path, data=self._dump_if_present(data), params=params, timeout=timeout)

    def patch(
        self, path: str, data: JSONValue, params: Optional[Dict[str, str]] = None, timeout: TimeoutType = CLIENT_TIMEOUT
    ) -> requests.Response:
        """Updates data in the BigDB REST API via the PATCH method.

        :param path: the path at which to update data. Does not include the prefix.
              (/api/v1/data).
        :param data: JSON serializable of the data to update.
        :param params: request parameters to attach
        :param timeout: Amount of time to wait for response before timing out.
            None indicates to wait forever.
            CLIENT_TIMEOUT indicates to use the default value from BigDbClient.
            A float is the number of seconds.
            Otherwise a urllib3.util.Timeout strategy can be used.
        :return: Response object
        """
        return self._request("PATCH", path, data=self._dump_if_present(data), params=params, timeout=timeout)

    def delete(
        self, path: str, params: Optional[Dict[str, str]] = None, timeout: TimeoutType = CLIENT_TIMEOUT
    ) -> requests.Response:
        """Deletes data from the BigDB REST API via the DELETE method.

        Parameters:

            :param path: the path from which to delete data. Does not include the prefix.
              (/api/v1/data).
            :param params: request parameters to attach
        :param timeout: Amount of time to wait for response before timing out.
            None indicates to wait forever.
            CLIENT_TIMEOUT indicates to use the default value from BigDbClient.
            A float is the number of seconds.
            Otherwise a urllib3.util.Timeout strategy can be used.
        :return: Response object
        """
        return self._request("DELETE", path, params=params, timeout=timeout)

    def schema(self, path: str = "", timeout: TimeoutType = CLIENT_TIMEOUT) -> Dict[str, Any]:
        """Retrieves the schema for a given path from BigDB.

            :param path: the path for which to retrieve the schema. Does not include the prefix
              (/api/v1/schema).
        :param timeout: Amount of time to wait for response before timing out.
            None indicates to wait forever.
            CLIENT_TIMEOUT indicates to use the default value from BigDbClient.
            A float is the number of seconds.
            Otherwise, a urllib3.util.Timeout strategy can be used.
        :return: Schema dict
        """
        url = self.url + SCHEMA_PREFIX + path
        request = requests.Request(method="GET", url=url)
        response = self._logged_request(request, timeout)
        return json.loads(response.text)

    def close(self) -> None:
        """Closes the client.
        If this client was created by user/password (i..e, it holds an interactive session),
        then logs out of the session. Persistent API Tokens are not deleted.
        """
        token = self.session.cookies.get_dict().get("session_cookie")
        if token:
            # This is a no-op/fine for api tokens
            self.root.core.aaa.session.logout.rpc()

    def _request(
        self,
        method: str,
        path: str,
        data: Optional[str] = None,
        params: Optional[Dict[str, str]] = None,
        rpc: bool = False,
        timeout: TimeoutType = CLIENT_TIMEOUT,
    ) -> requests.Response:
        """Low level request method; generally, use the specialized methods below."""
        url = self.url + (RPC_PREFIX if rpc else DATA_PREFIX) + path

        request = requests.Request(method=method, url=url, data=data, params=params)
        return self._logged_request(request, timeout=timeout)

    def _logged_request(self, request: requests.Request, timeout: TimeoutType) -> requests.Response:
        effective_timeout = self._effective_timeout(timeout)
        response = logged_request(session=self.session, request=request, timeout=effective_timeout)

        try:
            # Raise an HTTPError for 4xx/5xx codes
            response.raise_for_status()
        except requests.exceptions.HTTPError as e:
            if e.response.text:
                error_json = json.loads(e.response.text)
                # Attempt to capture the REST API error description and pass it along to the HTTPError
                if "description" in error_json:
                    e.args = (e.args[0] + ": " + error_json["description"],)
            raise
        return response

    def _dump_if_present(self, data: Optional[JSONValue]) -> Optional[str]:
        if data is not None:
            return json.dumps(data)
        else:
            return None

    def __enter__(self) -> "BigDbClient":
        return self

    def __exit__(self, type: Any, value: Any, trace_back: Any) -> None:
        """For using BigDbClient as a context manager (e.g., with "with"); closes the client on exit."""
        self.close()

    def __repr__(self) -> str:
        return "BigDbClient(%s)" % self.url


def _normalize(v: Any) -> str:
    """Helper method to normalize query values"""
    if isinstance(v, bool):
        # replace to use booleans to use strings in JSON-boolean style
        if v:
            return "'true'"
        else:
            return "'false'"
    repr_ = repr(v)
    if repr_.startswith("'") and repr_.endswith("'"):
        return "'" + urllib.parse.quote(repr_[1:-1]) + "'"
    else:
        return urllib.parse.quote(repr(v))


def logged_request(
    session: requests.Session, request: requests.Request, timeout: Optional[Union[float, urllib3.util.Timeout]]
) -> requests.Response:
    """Helper method that logs HTTP requests made by this library, if configured."""
    prepared = session.prepare_request(request)

    marker = "-" * 30
    if logger.isEnabledFor(logging.DEBUG):
        logger.debug(
            "%s Request: %s\n%s\n%s\n\n%s",
            marker,
            marker,
            (prepared.method or "") + " " + (prepared.url or ""),
            "\n".join("{}: {}".format(k, v) for k, v in prepared.headers.items()),
            prepared.body,
        )

    response = session.send(prepared, timeout=timeout)  # type: ignore[arg-type]

    if logger.isEnabledFor(logging.DEBUG):
        logger.debug(
            "%s Response: %s\n%s\n%s\n\n%s",
            marker,
            marker,
            response.status_code,
            "\n".join("{}: {}".format(k, v) for k, v in response.headers.items()),
            response.content,
        )

    return response


API_PREFIX = "/a"


@dataclass(frozen=True)
class ApiEndpointConfig:
    scheme: str
    port_no: int
    prefix: str


BIGDB_PROTO_PORTS = [
    ApiEndpointConfig(scheme="https", port_no=443, prefix=API_PREFIX),
    ApiEndpointConfig(scheme="https", port_no=8443, prefix=""),
    ApiEndpointConfig(scheme="http", port_no=8080, prefix=""),
]


def _is_valid_probe_response(url: str, response: requests.Response) -> bool:
    """Return True when a probe response is a usable BigDB success response.

    Older controllers can return GUI HTML with HTTP 200 for probe paths that are
    not actually backed by BigDB. Accept only JSON probe responses so HTML
    catch-all pages are rejected regardless of the validation path in use.
    """
    if response.status_code != 200:
        logger.debug("Probe to %s returned status %d; skipping", url, response.status_code)
        return False

    content_type, *_ct_params = response.headers.get("Content-Type", "").split(";", maxsplit=1)
    if content_type.lower().strip() == "application/json":
        return True
    logger.debug(
        "Probe to %s returned 200 but unexpected Content-Type %r; skipping",
        url,
        response.headers.get("Content-Type", ""),
    )
    return False


def _format_url_host(hostname: str) -> str:
    try:
        address = ipaddress.ip_address(hostname)
    except ValueError:
        return hostname

    return f"[{hostname}]" if isinstance(address, ipaddress.IPv6Address) else hostname


def guess_url(session: requests.Session, host: str, validate_path: str = "/api/v1/auth/healthy") -> str:
    """Guess the correct BigDB URL for a given host if not specified completely.
    :param session: requests session to use
    :param host: host as specified by the user. Scheme-less inputs stay in discovery
                 mode and must not include an explicit port or custom path prefix.
                 Explicit endpoints must be provided as full URLs with scheme.
    :param validate_path: BigDB path to use to validate the correctness of the guess
    :return fully qualified BigDB URL
    :raises EndpointDiscoveryError: No probed endpoint returned a usable BigDB response.
    """
    if re.match(r"^https?://", host):
        return host

    # Parse a URL without a scheme to detect invalid explicit ports or path prefixes.
    parsed = urlparse(f"//{host}")
    hostname = parsed.hostname
    if hostname is None:
        raise ValueError(f"Could not parse host from {host!r}")
    if parsed.port is not None:
        raise ValueError(f"Schemeless hosts must not include an explicit port: {host!r}")
    if parsed.path not in ("", "/"):
        raise ValueError(f"Schemeless hosts must not include a path prefix: {host!r}")
    hostname = _format_url_host(hostname)

    for endpoint in BIGDB_PROTO_PORTS:
        url = f"{endpoint.scheme}://{hostname}:{endpoint.port_no}{endpoint.prefix}"
        try:
            response = session.get(url + validate_path, timeout=2)
        except (requests.exceptions.ConnectionError, requests.exceptions.Timeout, requests.exceptions.RetryError) as e:
            logger.debug("Error connecting to %s: %s", url, str(e))
            continue
        if _is_valid_probe_response(url + validate_path, response):
            return url
    raise EndpointDiscoveryError("Could not find available BigDB service on {}".format(host))


def _attempt_login(
    session: requests.Session,
    url: str,
    username: str,
    password: str,
    timeout: Optional[Union[float, urllib3.util.Timeout]] = None,
) -> str:
    """Attempts to create an interactive BigDB session by calling the login endpoint
    with user and password.

    If successful, stores the resulting cookie in the provided requests objects.
    Raises a requests exception (e.g., requests.exceptions.HTTPError) on error.
    """
    auth_data = json.dumps({"user": username, "password": password})
    path = "/api/v1/rpc/controller/core/aaa/session/login"
    request = requests.Request(method="POST", url=url + path, data=auth_data)
    response = logged_request(session, request, timeout=timeout)

    # Raise for 4xx/5xx status codes
    response.raise_for_status()

    # If we reach here, status is 2xx (typically 200 for login endpoint)
    json_ = response.json()
    parsed_url = urlparse(url)
    url_path_prefix = parsed_url.path.rstrip("/")
    session_cookie_path = f"{url_path_prefix}/api"
    session_cookie = requests.cookies.create_cookie(
        name="session_cookie",
        value=json_["session-cookie"],
        path=session_cookie_path,  # type: ignore[arg-type]
    )
    session.cookies.set_cookie(session_cookie)
    return url


def connect(
    host: str,
    username: Optional[str] = None,
    password: Optional[str] = None,
    token: Optional[str] = None,
    login: Optional[bool] = None,
    verify_tls: bool = False,
    session_headers: Optional[Dict[str, str]] = None,
    timeout: Optional[Union[float, urllib3.util.Timeout]] = None,
    retries: RetriesType = None,
) -> BigDbClient:
    """Creates a connected BigDb client.

    Main entrypoint to pybsn.

    :param host: BigDB host to connect to. This can be a bare hostname/IP for endpoint
                 discovery (for example 1.2.3.4 or [2001:db8::1]), or a full BigDB URL
                 such as https://1.2.3.4:8443/ or https://controller.example/custom.

    To use user/password authentication (interactive session):
    :parameter username
    :parameter password

    To use an API token to authenticate against BigDB:
    :parameter token - API to use

    TLS verification:
    :parameter verify_tls: if set to True, requires that the BigDB API server has a valid/trusted
     management certificate configured.

    :parameter timeout Amount of time to wait for a response. None indicates
        to wait forever. The timeout value will be used as the default
        for future operations unless it is changed.

    :parameter retries: Optional retry configuration for failed HTTP requests.
        Applies during discovery, authentication and later requests. For bare
        hosts, each candidate uses the full retry budget with 2-second connect
        and read timeouts per attempt, plus backoff or Retry-After delays.
        A full URL skips discovery.
        None (default) - No automatic retries.
        int - Retry count (e.g., retries=3). Connection failures before sending
            a request are retried for all methods. Read failures while waiting for
            response headers are retried only for GET, HEAD, OPTIONS, PUT,
            DELETE, TRACE. Reading a response body is not retried, including
            when a partially received body stalls. Those methods also retry
            413, 429, 503 responses with a Retry-After header and honor its delay.
            POST/PATCH read errors and HTTP statuses are not retried.
            No exponential backoff.
        urllib3.util.retry.Retry - Full retry configuration object for advanced control.
            Use this to retry on HTTP status codes, configure backoff, or retry POST/PATCH.
            Example: retries=Retry(total=5, backoff_factor=1, status_forcelist=[503, 504],
                                   allowed_methods=["GET", "POST"]).

    (other parameters for advanced/internal use).

    :return A connected BigDBClient instance
    :raises EndpointDiscoveryError: Endpoint discovery found no usable BigDB service.
    :raises Exception on error
    """
    session = requests.Session()
    session.verify = verify_tls
    if session_headers:
        for k, v in session_headers.items():
            session.headers[k] = v

    # Mount HTTPAdapter with retry configuration if specified
    if retries is not None:
        adapter = requests.adapters.HTTPAdapter(max_retries=retries)
        session.mount("http://", adapter)
        session.mount("https://", adapter)

    url = guess_url(session, host)
    if login is None:
        login = (token is None) and username is not None and password is not None

    if login:
        assert username is not None and password is not None  # login=True implies both are not None
        _attempt_login(session=session, url=url, username=username, password=password, timeout=timeout)
    elif token:
        cookie = requests.cookies.create_cookie(name="session_cookie", value=token)
        session.cookies.set_cookie(cookie)
        request = requests.Request(method="GET", url=url + "/api/v1/data/controller/core/aaa/auth-context")
        response = logged_request(session, request, timeout=timeout)
        if response.status_code != 200:
            response.raise_for_status()

    return BigDbClient(url, session, timeout=timeout)
