"""Build a PowerFactory model of a case study from the OSM network export.

    py -3.10 Create_PowerGrid/Create_grid.py DE [ProjectName]

Run from the repository root with the Python version supported by your
PowerFactory installation (set POWERFACTORY_INSTALL_PATH and
POWERFACTORY_PYTHON_VERSION in .env). An existing project with the same name is
deleted and re-created.
"""
import sys, os
from pathlib import Path
import numpy as np
import pandas as pd
import logging
import re

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE.parent))   # repository root (package imports)
sys.path.insert(0, str(_HERE))          # Create_PowerGrid modules

from opensource_transmission_network.config import POWERFACTORY_INSTALL_PATH, POWERFACTORY_PYTHON_VERSION

sys.path.append(os.path.join(POWERFACTORY_INSTALL_PATH, "Python", POWERFACTORY_PYTHON_VERSION))
os.environ['PATH'] = POWERFACTORY_INSTALL_PATH + ';' + os.environ['PATH']

import powerfactory as pf
from functions_grid import *
from grid_logic import clean_str, parse_numbers, parse_numbers_all, check_field, check_wires, wire2num, wires_check_vs_V, select_generator_model, select_line_type

n_lines_typical = 0       # lines that use the typical bundle of their voltage level
n_lines_without_type = 0  # lines with no tower type for their voltage/circuits
from case_study import resolve_case_study_inputs
from grid_builders import build_sites, build_transformers, build_lines, build_loads, build_generators, build_manual_lines, build_external_grids
from loaders import osm_loader

#************************************************************************
# Utility Functions
#************************************************************************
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
def log_info(msg:str,out_pf:bool=True,out_log:bool=True):
    if out_pf:
            app.PrintInfo(msg)
    if out_log:
            logging.info(msg)
def log_warn(msg:str,out_pf:bool=True,out_log:bool=True):
    if out_pf:
            app.PrintWarn(msg)
    if out_log:
            logging.warning(msg)
def log_error(msg:str,out_pf:bool=True,out_log:bool=True):
    if out_pf:
            app.PrintError(msg)
    if out_log:
            logging.error(msg)    
def create_cubSW(Terminal:pf.DataObject,name:str)->pf.DataObject:
    '''
    Create a cubicle with a switch object
    return the Cubicle object
    '''

    Cubic=Terminal.CreateObject('StaCubic','T_'+name)
    switch_name = 'Switch'
    switch = Cubic.CreateObject('StaSwitch', switch_name)
    switch.on_off=1
    return Cubic
def replace_value_in_list(lst,a,b):
    return [b if x == a else x for x in lst]
def create2WTransformer(Site:pf.DataObject,Bushv:pf.DataObject,
                        Buslv:pf.DataObject,tr2w:pd.DataFrame,name='none')->pf.DataObject:
    '''
    Create a 2W Transformer
    return the 2W Transformer object
    '''
    Vhv=Bushv.uknom
    Vlv=Buslv.uknom
    if name=='none':
        name_Tr='Tr2_'+str(int(Vhv))+'_'+str(int(Vlv))
    else:
        name_Tr='Tr2_'+name+str(int(Vhv))+'_'+str(int(Vlv))
    
    Trf=Site.CreateObject('ElmTr2',name_Tr)
    CubicTr=Bushv.CreateObject('StaCubic','T_hv')
    CubicTr2=Buslv.CreateObject('StaCubic','T_lv')
    Trf.bushv=CubicTr
    Trf.buslv=CubicTr2
    tr_names=tr2w[(tr2w['utrn_h']==Vhv) & (tr2w['utrn_l']==Vlv)]['loc_name'].to_list()
    if tr_names==[]:
        log_warn('Type of transformer not found %s' %Trf.loc_name)
    else:
        tr_type=library.GetContents(tr_names[0],recursive=True)
        Trf.typ_id=tr_type[0]
    return Trf
def type_format_check_gen(Cols) ->int:
    # Still used by create_DB_gen() (raw per-case-study generator files, not
    # the common schema) - not dead code, kept despite create_gen() no
    # longer needing it after the select_generator_model() rewiring below.
    if 'Unit_ID' in Cols:
        data_type=1
    elif 'PNAME' in Cols:
        data_type=2
    elif 'UNIT_ID' in Cols:
        data_type=3
    elif 'PNAME_PLANT' in Cols:
        data_type=4
    else:
        data_type=1
        log_warn('No data type found, using default 1')
    return data_type
def create_gen(Net:pf.DataObject,
                     Bus_gen:pf.DataObject,
                     unit:pd.DataFrame,
                     sym:pd.DataFrame,Vgen=16.5,geo_flag=True)->pf.DataObject:
    #SS_name= GNode
    Gen_name = str(unit['NAME'].values[0]).replace(',', '')
    S_gen = unit['CAPACITY_MW'].values[0]
    P_min = 0
    T_gen = unit['FUEL_TYPE'].values[0]

    if geo_flag==True:
        lat=float(unit['LAT'].values[0])
        lon=float(unit['LON'].values[0])
    else:
        lat=0
        lon=0
    gen_models = pd.DataFrame({
        'fuel_type': ['NGAS', 'GAS', 'COAL', 'LOIL', 'OIL', 'NUCLEAR', 'SOLAR', 'WIND', 'HYDRO', 'BIOMASS', 'STORAGE', 'OTHF', 'PUMPHYDRO'],
        'TypeModel': ['ElmSym', 'ElmSym', 'ElmSym', 'ElmSym', 'ElmSym', 'ElmSym', 'ElmGenStat', 'ElmGenStat', 'ElmSym', 'ElmSym', 'ElmGenStat', 'ElmGenStat', 'ElmGenStat'],
        'gtype': ['gas', 'gas', 'coal', 'oil', 'oil', 'nuc', 'pv', 'wgen', 'hydr', 'bgas', 'stor', 'othg', 'othg'],
    })
    TypeModel, gtype = select_generator_model(T_gen, gen_models)
    Gen=Net.CreateObject(TypeModel,'G'+gtype+'_'+str(Gen_name))
    Gen.cCategory=gtype
    Gen.i_mot=0

    Gen.GPSlat=lat
    Gen.GPSlon=lon
    # Setting Parameters Generator
    Gen.Pini_uc=0
    
    #gtype=Gen.cCategory
    CubicGen=create_cubSW(Bus_gen,'C_gen')
    Gen.bus1=CubicGen
    if TypeModel=='ElmGenStat':
        Gen.sgn=S_gen
        Gen.Pmax_uc=int(S_gen)
        Gen.Pmin_uc=int(P_min)
        Gen.qmin=-0.3287  #According to IEEE 2800 2022
        Gen.qmax=0.3287
        if Gen.P_max==0:
            Gen.outserv=1
        return Gen
            # For two types of generators, 50MVA and 200MVA
    if TypeModel=='ElmSym':
        power_gen=sym[(sym['chr_name'].str.contains(gtype, case=False))]['sgn'].to_list()
        if power_gen==[]:
            log_warn('Power of generator not found %s' %gtype)  
        else:
            units_power=[S_gen/x for x in power_gen]
            units_power = pd.Series(units_power).dropna().tolist()
            unit_gt_1=[x for x in units_power if x>=1]
            if unit_gt_1==[]:
                min_unit=max(units_power)

                log_warn('all units larger than sgn %s' %min_unit)
            else:
                min_unit=min(unit_gt_1)
                #log_warn('Set unit  %s' %min_unit)
            idx_power=units_power.index(min_unit)
            Spower=power_gen[idx_power]

        gen_names=sym[(sym['sgn']==Spower) & (sym['chr_name'].str.contains(gtype, case=False))]['loc_name'].to_list()
        if gen_names==[]:
            log_warn('Type of generator not found %s' %Gen.cCategory)
        else:
            Gen_type=library.GetContents(gen_names[0],recursive=True)
            Gen.typ_id=Gen_type[0]
            if Spower==0:
                n_units=1
            else:
            
                n_units=int(np.ceil(S_gen/Spower))
            if n_units>1:
                Gen.ngnum=n_units
                Gen.Pmax_uc=int(S_gen)/n_units
                Gen.Pmin_uc=int(P_min)/n_units
            else:
                Gen.ngnum=1
                Gen.Pmax_uc=int(S_gen)
                Gen.Pmin_uc=int(P_min)
            Gen.P_max=Spower
            

        if Gen.P_max==0:
            Gen.outserv=1

        return Gen
    return Gen
def create_DB_gen(Files, output_sym_file):
    #Creating Database of Synchronous Generators
    Synch_gen=pd.DataFrame(columns=['loc_name','sgn','ugn','cosn','nphase','chr_name','Q_max','Q_min','x0sy','r0sy','x2sy','r2sy','rstr','xl'])
    # loc_name,sgn,ugn,cosn,nphase,chr_name,Q_max,Q_min,x0sy,r0sy,x2sy,r2sy,rstr,xl
    gen_models={
    'fuel_type': ['NGAS','GAS','COAL','LOIL','OIL','NUCLEAR','SOLAR','WIND','HYDRO','BIOMASS','STORAGE','OTHF'],
    'TypeModel': ['ElmSym','ElmSym','ElmSym','ElmSym','ElmSym','ElmSym','ElmGenStat','ElmGenStat','ElmSym','ElmSym','ElmGenStat','ElmGenStat'],
    'gtype': ['gas','gas','coal','oil','oil','nuc','pv','wgen','hydr','bgas','stor','othg']
    }
    gen_models=pd.DataFrame(gen_models)
    for file in Files:
        generators=pd.read_csv(file)
        Cols=generators.columns
        data_type=type_format_check_gen(Cols)

        for fuel_type in gen_models['fuel_type']:
            if data_type==1:
                Max_capacities=generators.loc[generators['FuelType']==fuel_type]['Pmax'].unique()
            elif data_type==2:
                Max_capacities=generators.loc[generators['PLFUELCT']==fuel_type]['NAMEPCAP'].unique()
            elif data_type==4:
                Max_capacities=generators.loc[generators['PLFUELCT']==fuel_type]['NAMEPCAP_GEN'].unique()
            
            gtype=gen_models.loc[gen_models['fuel_type']==fuel_type]['gtype'].values[0]
            TypeModel=gen_models.loc[gen_models['fuel_type']==fuel_type]['TypeModel'].values[0]
            if TypeModel=='ElmSym':
            #loc_name,sgn,ugn,cosn,nphase,chr_name,Q_max,Q_min,x0sy,r0sy,x2sy,r2sy,rstr,xl
            #Gen_gas_200MVA_16.5,200,16.5,0.9,3,gas,225,-225,0.1,0,0.2,0,0,0.122
                for CAPmax in Max_capacities:
                    name = fuel_type + '_' + str(CAPmax)
                    synch=pd.DataFrame([{
                        'loc_name': name,
                        'sgn': CAPmax,
                        'ugn': 16.5,
                        'cosn': 0.9,
                        'nphase': 3,
                        'chr_name': gtype,
                        'Q_max': CAPmax * 0.5,
                        'Q_min': -CAPmax * 0.5,
                        'x0sy': 0.1,
                        'r0sy': 0.0,
                        'x2sy': 0.2,
                        'r2sy': 0.0,
                        'rstr': 0.0,
                        'xl': 0.122
                    }])
                    Synch_gen=pd.concat([Synch_gen,synch],ignore_index=False)
                    
    Synch_gen.to_csv(output_sym_file,index=False)
    log_info('Synchronous Generator Database created')
def progess_display(Total_iterations:int,i:int,resolution=10):
    if resolution == 0:
        log_warn(f'Resolution must be different from zero: {resolution}')
        return

    if Total_iterations == 0:
        log_info('Nothing to do')
        return

    step = max(1, Total_iterations // resolution)  # Ensure step is at least 1

    if i % step == 0:
        progress = (i / Total_iterations) * 100
        log_info(f"  Progress: {progress:.0f}% ({i}/{Total_iterations})")
def find_owner(owner_desc:str,owners,Owner_folder)-> pf.DataObject:
    """
    Find the owner of the project
    :return: Owner object
    """    
    if pd.isna(owner_desc):
        owner_desc='Not Available'
    else:
        owner_desc=str(owner_desc)
    own_name = owners[owners['desc'].str.contains(re.escape(owner_desc),case=False) ]['loc_name'].to_list()
    
    if own_name!=[]:
        lin_own=Owner_folder.GetContents(own_name[0],recursive=True)
    else:
        lin_own=[]
        log_warn('No owner identified: %s' %owner_desc)
    
    return lin_own
def create_line(Net,library,Lname,for_name,coordinates,Length,
                line_feature,V_lin_nom,tow,owner) ->pf.DataObject:
    """Create one ElmLne. The tower type is chosen by grid_logic.select_line_type():
    voltage level and number of circuits, and the OSM bundle size (`wires`) when the
    conductor table has that variant; otherwise the typical bundle of the voltage level.
    """
    global n_lines_typical, n_lines_without_type
    circuits_v=int(line_feature[0]) if line_feature[0] else 1
    wires_v=wire2num(line_feature[2]) if line_feature[2] else 0
    Lin1=Net.CreateObject('ElmLne',Lname)
    Lin1.for_name=for_name
    Lin1.uknom=V_lin_nom
    tow_name, cond_name, used_typical = select_line_type(cond, tow, V_lin_nom, circuits_v, wires_v)
    if tow_name is not None:
        tow_type=library.GetContents(tow_name,recursive=True)
        Lin1.typ_id=tow_type[0]
        n_lines_typical += int(used_typical)
    else:
        n_lines_without_type += 1
        log_warn('No line type for %s (Voltage: %s kV, circuits: %s, wires: %s)' %(Lin1.loc_name,str(int(V_lin_nom)),circuits_v,wires_v))
    Lin1.nlnum=min(circuits_v,2)  # tower types have at most two circuits (as in the paper model)
    Lin1.dline=Length #in km
    Lin1.SetAttribute('c:GPScoords',coordinates.tolist())
    if owner!=[]:
        Lin1.SetAttribute('pOwner',owner)
    return Lin1
def find_sub(Line,line_from_id,Nodes_data_find) ->pf.DataObject:
    """
    Create lines in the network
    :param Net: PowerFactory network
    """
    
    try:
        Site=None
        source_id='ST_'+str(Line[line_from_id])

        if source_id in Nodes_data_find.index:
            Site=Nodes_data_find.loc[source_id]['SITE_OBJ']
            Sbs_src=Site.GetChildren(0,'*.ElmSubStat')
        else:
            log_warn('No Site found for this line %s' %Lin1.loc_name)
            log_warn('Source ID: %s' %source_id)
            Sbs_src=[]

    except Exception as error:
        log_error('Node_not ID: %s name source:' %(source_id))
        log_error('Err: %s' %error)
    return Sbs_src

def find_bus(Sbs_src,uknom,tol_node) ->pf.DataObject:
    bus_src_found=False

    for bus in Sbs_src:
        #Check if Bus is within 3% of Nominal Voltage
        Node_V_nom=bus.GetAttribute('cUnom')
        Bus_detection=(Node_V_nom>=(uknom*(1-tol_node)) and Node_V_nom<=(uknom*(1+tol_node)))
        if Bus_detection:
            bus_src=bus.GetChildren(0,'*.ElmTerm')[0]
            bus_src_found=True
            break
    
    if not bus_src_found :
        log_warn('Bus at %s kV not found in %s' %(uknom, Sbs_src[0].loc_name if Sbs_src else 'site without substations'))
        bus_src=None
    return bus_src

if __name__ == "__main__":
    # ************************************************************************
    ## INPUT DATA
    # ************************************************************************
    # Usage (repository root, PowerFactory's Python):
    #   py -3.10 Create_PowerGrid/Create_grid.py DE [ProjectName]
    # WARNING: an existing PowerFactory project with the same name is deleted and re-created.
    case_study = sys.argv[1] if len(sys.argv) > 1 else 'DE'

    case_inputs = resolve_case_study_inputs(case_study)
    tr2w_file = case_inputs['tr2w_file']
    tr3w_file = case_inputs['tr3w_file']
    tow_file = case_inputs['tow_file']
    con_file = case_inputs['con_file']
    sym_file = str(Path(case_inputs['data_dir']).parents[2] / 'interim' / f'TypSym_{case_study}.csv')  # generated below
    lod_file = case_inputs['lod_file']
    lne_file = case_inputs['lne_file']
    owner_file = case_inputs['owner_file']
    areas_file = case_inputs['areas_file']
    Vgen = case_inputs['vgen']

    prj_name = sys.argv[2] if len(sys.argv) > 2 else f'OTG_{case_study}'
    grd_name = f'{case_study}_Grid'
    Vmin = 99  # Minimum Voltage to analyze [kV]
    tol_node = .02  # Tolerance of Line Voltage and Node Voltage [p.u]
    geo_flag = True

    ## Generator files (raw, case-study-specific - only create_DB_gen() still reads these directly)
    Generator_files = [str(case_inputs['loader_args']['generators_path'])]

    loaded = osm_loader(**case_inputs['loader_args'])
    Nodes = loaded['nodes']
    Lines = loaded['lines']
    Transformers = loaded['transformers']
    Generators = loaded['generators']
    Loads = loaded['loads']

    # Set log file path (customize as needed)
    log_dir = "logs"
    os.makedirs(log_dir, exist_ok=True)
    log_path = os.path.join(log_dir, "powerfactory_script.log")

    # Configure logging
    restart_logging(log_path)
    logging.info("Log started")

    try:
        ## Open Application

        app = pf.GetApplication()
        if app is None:
            raise SystemExit('PowerFactory could not start: check the licence (server/dongle) and POWERFACTORY_INSTALL_PATH')
        app.ClearOutputWindow() # limpia la ventana de comandos


        ## Open Active Projec

        restult=app.ActivateProject(prj_name)
        if restult :
            proj=app.CreateProject(prj_name,grd_name)
            log_info('Project Created: %s' %proj.loc_name)
            logging.info('Project Created: %s' %proj.loc_name)
        else:
            proj=app.GetActiveProject()
            proj.Deactivate()  # an active project cannot be deleted (PowerFactory would create '<name>(1)')
            proj.Delete()
            proj=app.CreateProject(prj_name,grd_name)
            log_info('Project Loaded: %s' %proj.loc_name)
            logging.info('Project Created: %s' %proj.loc_name)

        library = app.GetProjectFolder("equip")
        NetData=app.GetProjectFolder('netdat')
        log_info('NetData Loaded: %s' %NetData.loc_name)
        logging.info('NetData Loaded: %s' %NetData.loc_name)
        Net=NetData.GetChildren(0,grd_name)[0]  
        log_info('Net Loaded: %s' %Net.loc_name)
        logging.info('Net Loaded: %s' %Net.loc_name)
        Owner_folder=NetData.GetChildren(0,'Owners')[0]
        Area_folder=NetData.GetChildren(0,'Areas')[0]

        create_DB_gen(Generator_files, sym_file)  # synchronous-machine types for the generator sizes of this case

        #Loading Data
        tr2w=pd.DataFrame(pd.read_csv(tr2w_file))
        tr3w=pd.DataFrame(pd.read_csv(tr3w_file))
        cond=pd.DataFrame(pd.read_csv(con_file)) if con_file is not None else pd.DataFrame()
        tow=pd.DataFrame(pd.read_csv(tow_file)) if tow_file is not None else pd.DataFrame()
        sym=pd.DataFrame(pd.read_csv(sym_file))
        lod=pd.DataFrame(pd.read_csv(lod_file)) if lod_file is not None else pd.DataFrame()
        lne=pd.DataFrame(pd.read_csv(lne_file))
        owners=pd.DataFrame(pd.read_csv(owner_file))
        areas=pd.DataFrame(pd.read_csv(areas_file))


        # Setting parameters -
        set_parameters_elm('TypTr2', tr2w)
        set_parameters_elm('TypTr3', tr3w)
        if con_file is not None:
            set_parameters_elm('TypCon', cond) #Conductors must be set before Towers
        if tow_file is not None:
            set_parameters_elm('TypTow', tow)
        set_parameters_elm('TypSym', sym)
        if lod_file is not None:
            set_parameters_elm('TypLod', lod)
        set_parameters_elm('TypLne', lne)
        set_parameters_elm('ElmOwner', owners,'netdat','Owners')
        set_parameters_elm('ElmArea', areas,'netdat','Areas')
        log_info('equipment created' )

        # Creating Substations

        # Voltage levels are contained in Substations
        # Bus Bars are contained in the Voltage Level

        #SUB	lat	lon	voltage	geometry	degree
        log_info('Creating SubStations')
        Nodes_data_find = build_sites(Net, Area_folder, Nodes, Vmin, geo_flag)

        # Creating transformers for every site with 2 or 3 voltage-level buses
        num_tr=0
        Sub_mult_vol_no_trf=0
        for site_key, site_row in Nodes_data_find.iterrows():
            Site = site_row['SITE_OBJ']
            Node_ID = site_key.replace('ST_', '', 1)
            Sbs = Site.GetChildren(0, '*.ElmSubstat')
            number_of_nodes = len(Sbs)
            match number_of_nodes:
                case 2:
                    bus=Sbs[0].GetChildren(0,'*.ElmTerm')
                    if bus !=[]:
                        Bus1=bus[0]
                    else:
                        log_warn('No Bus found in Substation %s Node: %s' %(Sbs[0].loc_name,Node_ID))
                    bus=Sbs[1].GetChildren(0,'*.ElmTerm')
                    if bus !=[]:
                        Bus2=bus[0]
                    else:
                        log_warn('No Bus found in Substation %s Node: %s' %(Sbs[0].loc_name,Node_ID))

                    #identifying bus voltages according to voltage and creating cubicles
                    if Bus1.uknom>Bus2.uknom:
                        build_transformers(Site,Bus1,Bus2,Transformers,Node_ID,tr2w,create2WTransformer)
                    else:
                        build_transformers(Site,Bus2,Bus1,Transformers,Node_ID,tr2w,create2WTransformer)
                    num_tr+=1
                case 3:
                    Bus1=Sbs[0].GetChildren(0,'*.ElmTerm')[0]
                    Bus2=Sbs[1].GetChildren(0,'*.ElmTerm')[0]
                    Bus3=Sbs[2].GetChildren(0,'*.ElmTerm')[0]

                    if Bus1.uknom>Bus2.uknom>Bus3.uknom:
                        build_transformers(Site,Bus1,Bus2,Transformers,Node_ID,tr2w,create2WTransformer)
                        build_transformers(Site,Bus2,Bus3,Transformers,Node_ID,tr2w,create2WTransformer)
                    elif Bus1.uknom>Bus3.uknom>Bus2.uknom:
                        build_transformers(Site,Bus1,Bus3,Transformers,Node_ID,tr2w,create2WTransformer)
                        build_transformers(Site,Bus3,Bus2,Transformers,Node_ID,tr2w,create2WTransformer)
                    elif Bus2.uknom>Bus1.uknom>Bus3.uknom:
                        build_transformers(Site,Bus2,Bus1,Transformers,Node_ID,tr2w,create2WTransformer)
                        build_transformers(Site,Bus1,Bus3,Transformers,Node_ID,tr2w,create2WTransformer)
                    elif Bus2.uknom>Bus3.uknom>Bus1.uknom:
                        build_transformers(Site,Bus2,Bus3,Transformers,Node_ID,tr2w,create2WTransformer)
                        build_transformers(Site,Bus3,Bus1,Transformers,Node_ID,tr2w,create2WTransformer)
                    elif Bus3.uknom>Bus1.uknom>Bus2.uknom:
                        build_transformers(Site,Bus3,Bus1,Transformers,Node_ID,tr2w,create2WTransformer)
                        build_transformers(Site,Bus1,Bus2,Transformers,Node_ID,tr2w,create2WTransformer)
                    elif Bus3.uknom>Bus2.uknom>Bus1.uknom:
                        build_transformers(Site,Bus3,Bus2,Transformers,Node_ID,tr2w,create2WTransformer)
                        build_transformers(Site,Bus2,Bus1,Transformers,Node_ID,tr2w,create2WTransformer)
                    num_tr+=2
                case 4:
                    Text='Case 4 not implemented: review S/E'+Site.loc_name
                    log_warn(Text)
                case 5:
                    Text='Case 5 not implemented: review S/E'+Site.loc_name
                    log_warn(Text)
                case _:
                    Sub_mult_vol_no_trf+=1

        log_info('Elements created Sites: %i, Transf pairs: %i' %(len(Nodes_data_find),num_tr))
        log_info('Tap Buses with different voltage No transformer: %i' %(Sub_mult_vol_no_trf))

        ## Creating Transmission Lines

        log_info(f'Creating Transmission Lines ({len(Lines)})')
        build_lines(Net, library, Nodes_data_find, Lines, owners, Owner_folder, cond, tow, Vmin,
                    create_line, find_sub, find_bus, create_cubSW, find_owner, tol_node)
        log_info('Transmission Lines Created')
        # Optional manual topology fixes of the case study (data/elements/ManualLines_<case>.csv,
        # ExternalGrids_<case>.csv), e.g. lines missing in OSM and boundary external grids
        manual_file = case_inputs['manual_lines_file']
        if Path(manual_file).exists():
            build_manual_lines(Net, library, Nodes_data_find, pd.read_csv(manual_file), find_bus, create_cubSW, tol_node)
        xnet_file = case_inputs['external_grids_file']
        if Path(xnet_file).exists():
            build_external_grids(Nodes_data_find, pd.read_csv(xnet_file), find_bus, create_cubSW, tol_node)

        ## Creating Loads

        log_info(f'Creating Loads ({len(Loads)})')
        build_loads(Nodes_data_find, Loads, create_cubSW)

        ## Creating Generators to the system

        log_info(f'Creating Generators ({len(Generators)})')
        build_generators(Net, Nodes_data_find, Generators, sym, Vgen, create_gen, tr2w, create2WTransformer)

        log_info('Lines with the typical bundle of their voltage level: %i; lines without type: %i'
                 %(n_lines_typical, n_lines_without_type))
        log_info('Load hour: %s; total load %.0f MW' %(Loads.attrs.get('demand_hour'), Loads['CAPACITY_MW'].sum()))

        log_info('** Well Done **')

    except pf.ExitError as error:
        log_info(error)
        msg='error.code = %d' % error.code
        log_info(msg)
