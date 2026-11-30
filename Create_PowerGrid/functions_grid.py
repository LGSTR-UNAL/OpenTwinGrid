import powerfactory as pf
import numpy as np
import unicodedata as ucd
import pandas as pd
import openpyxl as oxl
import re

app=pf.GetApplication()
def set_parameters_elm(class_keyword:str, Values:pd.DataFrame, type='equip',sub_folder=None) -> int:
    '''
    Description:
                Set Parameters for different Models to be created in a specific project.

    Arguments:
                class_keyword: key work of PowerFactory Library
                elm_attr: List of attributes of each element
                parameters: lista de encabezados para el DataFrame
    '''
    if type=='equip':
        library = app.GetProjectFolder("equip")
    else:
        library = app.GetProjectFolder(type)
        if sub_folder!=None:
            library=library.GetChildren(0,str(sub_folder))[0]
            if library==[]:
                app.PrintError('No subfolder found %s' %sub_folder)
                return -1

    #library = app.GetProjectFolder("equip")  # "blk" is the library root
    labels=Values.columns.to_list()
    labels.remove('loc_name')
    typ_objs = library.GetContents("*."+class_keyword, recursive=True)
    obj_names=list()

    try:
        if typ_objs==[]:
            #text="No "+class_keyword+" objects found in the library."
            #app.PrintInfo(text)
            #print(text)
            for i in range(len(Values)):
                new_obj=library.CreateObject(class_keyword, Values.iloc[i]['loc_name'])
                set_parm_newobj(new_obj,labels,Values.iloc[i],library)
        else:
            for obj in typ_objs:
                obj_names.append(obj.loc_name)
            text=f"Found {len(typ_objs)} {len(class_keyword)} object(s):"
            app.PrintInfo(text)
            for i in range(len(Values)):
                if Values.iloc[i]['loc_name'] in obj_names:  #Check if the element exists
                    j=obj_names.index(Values.iloc[i]['loc_name'])
                    app.PrintInfo(f"- {typ_objs[j].GetFullName()}")
                    new_obj=typ_objs[j]
                else:
                    new_obj=library.CreateObject(class_keyword, Values.iloc[i]['loc_name']) #Create a new element
                    app.PrintInfo('Object created: %s' %new_obj.loc_name)
                set_parm_newobj(new_obj,labels,Values.iloc[i],library)

                
    except Exception as error:
        app.PrintError(error)
        print(error)
        return -1
            
    return 0
def set_parm_newobj(new_obj:pf.DataObject, labels:list, Values:pd.DataFrame, library:pf.DataObject) -> int:
    try:
        #app.PrintInfo('Setting Type element * new code')   
        j=0 #Counter of parameters not set
        for param in labels:
            param_type=new_obj.GetAttributeType(param)
       
            match param_type:
                case -1:

                    text='invalid parameter: '+new_obj.loc_name+'.' + param + '_: '+str(Values[param]) # invalid
                    app.PrintWarn(text)
                    j+=1
                case 0 | 9: # integer

                    new_obj.SetAttribute(param,int(Values[param]))
                case 1 | 10:

                    a=np.matrix(int(Values[param]))
                    new_obj.SetAttribute(param,a.tolist())
                case 2 :

                    new_obj.SetAttribute(param,float(Values[param]))
                case 3 :

                    b=list()
                    a=(float(Values[param]))
                    b.append(a)
                    new_obj.SetAttribute(param,b)
                case 4:  #OBJECT_MAT

                    a=np.matrix(Values[param])
                    new_obj.SetAttribute(param,a.tolist())
                case 5 :
                    app.PrintInfo('Case 5 %s' %param)
                    typ_o=library.GetContents(Values[param], recursive=True)
                    if typ_o!=[]:
                        new_obj.SetAttribute(param,typ_o[0])
                    else:
                        text='Not founded Object in Database: '+new_obj.loc_name+'.'+param
                        app.PrintWarn(text)
                        j+=1
                case 6 :
                    
                    a=str(Values[param])
                    pr_list=a.strip('[]').split(';')
                    
                    list_attributes=list()

                    for i in range(len(pr_list)):
                        

                            typ_o=library.GetContents(pr_list[i], recursive=True)
                            if typ_o!=[]:
                                list_attributes.append(typ_o[0])
                            else:
                                text='Not founded Object in Database: '+new_obj.loc_name+'.'+param
                                app.PrintWarn(text)
                                j+=1
                    if list_attributes!=[]:
                        new_obj.SetAttribute(param,list_attributes)
                    else:  
                        app.PrintWarn('**Case 6: No parameters set' %param)
                    
                       
                case 7:

                    new_obj.SetAttribute(param,str(Values[param]))
                case 8:

                    b=list()
                    a=(str(Values[param]))
                    b.append(a)
                    new_obj.SetAttribute(param,b)
                case _:
                    j+=1
                    text='No defined yet: ' + param + '_: '+Values[param]
                    app.PrintWarn(text) # invalid

            #text="** Param set: "+new_obj.loc_name+'.'+param+' value: ',Values[param]
            #app.PrintInfo(text)
            
        #print('Number parameters set: '+str(len(labels)-j)+'/'+str(len(labels)))
        #print('Setting Type element complete')
    except Exception as error:
        #app.PrintError(error)
        app.PrintError(error)
        print('ERROR %s, param: %s, obj name: %s' %(param_type,param,new_obj.loc_name))
        
        print(error)
        return -1

    return 0 
