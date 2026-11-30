import logging

def log_info(msg:str,out_pf:bool=True,out_log:bool=True,out_console:bool=True):
    if out_pf:
            app.PrintInfo(msg)
    if out_log:
            logging.info(msg)
    if out_console:
            print('[Info]: '+msg)
def log_warn(msg:str,out_pf:bool=True,out_log:bool=True,out_console:bool=True):
    if out_pf:
            app.PrintWarn(msg)
    if out_log:
            logging.warning(msg)
    if out_console:
            print('[Warn]: '+msg)
def log_error(msg:str,out_pf:bool=True,out_log:bool=True,out_console:bool=True):
    if out_pf:
            app.PrintError(msg)
    if out_log:
            logging.error(msg)
    if out_console:
            print('[Error]: '+msg)
def restart_logging(log_path="logs/new_log.log"):
    for handler in logging.root.handlers[:]:
        logging.root.removeHandler(handler)

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        handlers=[
            logging.FileHandler(log_path, mode='w'),
            logging.StreamHandler()
        ]
    ) 