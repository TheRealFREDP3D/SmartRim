using HarmonyLib;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;
using RimWorld;
using System;
using System.Collections.Generic;
using System.IO;
using System.Net;
using System.Text;
using System.Threading;
using Verse;

namespace SmartRimMod
{
    [StaticConstructorOnStartup]
    public static class SmartRimMod
    {
        private static HttpListener? _httpListener;
        private static Thread? _serverThread;
        private static readonly object _serverLock = new object();
        private static bool _isRunning = false;
        private static readonly Queue<HttpListenerContext> _requestQueue = new Queue<HttpListenerContext>();
        private static readonly ManualResetEvent _queueSignal = new ManualResetEvent(false);
        private static Thread? _dispatcherThread;

        static SmartRimMod()
        {
            Harmony harmony = new Harmony("SmartRimMod");
            harmony.PatchAll();

            // Register RPC methods
            StateMethods.Register();
            CounselorMethods.Register();
            TimeMethods.Register();
            UiMethods.Register();
            HealthMethods.Register();
            ReflexMethods.Register();
            FullAutoMethods.Register();

            Log.Message("[SmartRim] Mod loaded, starting HTTP server on port 8788...");
            StartServer();
        }

        public static void StartServer()
        {
            lock (_serverLock)
            {
                if (_isRunning) return;

                _httpListener = new HttpListener();
                _httpListener.Prefixes.Add("http://localhost:8788/");
                _httpListener.Start();
                _isRunning = true;

                _serverThread = new Thread(ListenerLoop) { IsBackground = true, Name = "SmartRim-HTTP-Listener" };
                _serverThread.Start();

                _dispatcherThread = new Thread(DispatcherLoop) { IsBackground = true, Name = "SmartRim-HTTP-Dispatcher" };
                _dispatcherThread.Start();

                Log.Message("[SmartRim] HTTP server started on http://localhost:8788/");
            }
        }

        public static void StopServer()
        {
            lock (_serverLock)
            {
                if (!_isRunning) return;
                _isRunning = false;
                _httpListener?.Stop();
                _httpListener?.Close();
                _queueSignal.Set();
                Log.Message("[SmartRim] HTTP server stopped.");
            }
        }

        private static void ListenerLoop()
        {
            while (_isRunning)
            {
                try
                {
                    HttpListenerContext context = _httpListener.GetContext();
                    lock (_requestQueue)
                    {
                        _requestQueue.Enqueue(context);
                    }
                    _queueSignal.Set();
                }
                catch (HttpListenerException) when (!_isRunning)
                {
                    break;
                }
                catch (Exception ex)
                {
                    Log.Error($"[SmartRim] Listener error: {ex.Message}");
                }
            }
        }

        private static void DispatcherLoop()
        {
            while (_isRunning)
            {
                _queueSignal.WaitOne();

                HttpListenerContext context;
                lock (_requestQueue)
                {
                    if (_requestQueue.Count == 0)
                    {
                        _queueSignal.Reset();
                        continue;
                    }
                    context = _requestQueue.Dequeue();
                }

                try
                {
                    HandleRequest(context);
                }
                catch (Exception ex)
                {
                    Log.Error($"[SmartRim] Request handling error: {ex.Message}");
                    WriteErrorResponse(context, 500, "Internal server error");
                }
            }
        }

        private static void HandleRequest(HttpListenerContext context)
        {
            if (context.Request.HttpMethod != "POST")
            {
                WriteErrorResponse(context, 405, "Method not allowed");
                return;
            }

            string requestBody;
            using (var reader = new StreamReader(context.Request.InputStream, context.Request.ContentEncoding))
            {
                requestBody = reader.ReadToEnd();
            }

            JObject request;
            try
            {
                request = JObject.Parse(requestBody);
            }
            catch
            {
                WriteErrorResponse(context, 400, "Invalid JSON");
                return;
            }

            string method = request["method"]?.ToString();
            JObject @params = request["params"] as JObject;
            string id = request["id"]?.ToString();

            JObject response = RpcRegistry.Dispatch(method, @params);
            response["id"] = id;
            response["jsonrpc"] = "2.0";

            WriteResponse(context, response);
        }

        private static void WriteResponse(HttpListenerContext context, JObject response)
        {
            try
            {
                byte[] buffer = Encoding.UTF8.GetBytes(response.ToString(Formatting.None));
                context.Response.ContentType = "application/json";
                context.Response.ContentLength64 = buffer.Length;
                context.Response.OutputStream.Write(buffer, 0, buffer.Length);
                context.Response.OutputStream.Flush();
            }
            catch (Exception ex)
            {
                Log.Error($"[SmartRim] WriteResponse error: {ex.Message}");
            }
            finally
            {
                try { context.Response.Close(); } catch { }
            }
        }

        private static void WriteErrorResponse(HttpListenerContext context, int code, string message)
        {
            context.Response.StatusCode = code;
            var error = new JObject { ["error"] = message };
            WriteResponse(context, error);
        }

        internal static void EnqueueMainThreadAction(Action action)
        {
            LongEventHandler.QueueLongEvent(action, "SmartRim MainThread", false, null);
        }
    }

    public static class RpcRegistry
    {
        private static readonly Dictionary<string, Func<JObject, JObject>> _methods = new Dictionary<string, Func<JObject, JObject>>();

        public static void Register(string methodName, Func<JObject, JObject> handler)
        {
            _methods[methodName] = handler;
        }

        public static JObject Dispatch(string method, JObject @params)
        {
            if (_methods.TryGetValue(method, out var handler))
            {
                try
                {
                    return handler(@params);
                }
                catch (Exception ex)
                {
                    return ErrorResponse(ex.Message);
                }
            }
            return ErrorResponse($"Method not found: {method}");
        }

        public static JObject SuccessResponse(object? result = null)
        {
            var resp = new JObject { ["ok"] = true };
            if (result != null)
            {
                resp["result"] = JToken.FromObject(result);
            }
            return resp;
        }

        public static JObject ErrorResponse(string message)
        {
            return new JObject { ["ok"] = false, ["error"] = message };
        }
    }
}